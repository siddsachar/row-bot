"""Sign in with GitHub (GH1): Row-Bot's own GitHub OAuth app, with GitHub's device flow (RFC 8628).

The person gets a short code, enters it at github.com/login/device on any device and allows Row-Bot; nothing is
installed and no token is pasted. Device flow needs no client secret, so Row-Bot's app is a public client and only
its client ID ships. The token GitHub issues is kept in the keychain (``account_tokens``, ``github``) with who
signed in, and :mod:`row_bot.github_account` uses it before a pasted token or the GitHub CLI's sign-in. Removing
it here leaves GitHub's own record of the app: the person revokes that at github.com/settings/applications.

Contacts only github.com and api.github.com, and only when the person signs in.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from row_bot import account_tokens

logger = logging.getLogger(__name__)

# Row-Bot's GitHub OAuth app (device flow on, no client secret, user tokens that don't expire, as the GitHub CLI's).
# A client ID is public: it names the app on GitHub's page, and gives nothing without the person's own code there.
ROW_BOT_CLIENT_ID = "Ov23liDQFpyEgTJ92tN3"
DEVICE_URL = "https://github.com/login/device/code"
TOKEN_URL = "https://github.com/login/oauth/access_token"
USER_URL = "https://api.github.com/user"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
# What the GitHub CLI asks for too: repositories (issues, pull requests, code) and the person's organisations.
SCOPES = ("repo", "read:org")
REVOKE_PAGE = "https://github.com/settings/applications"
TIMEOUT = 20.0
_CLIENT_ID = re.compile(r"(?:Ov23|Iv1\.)[A-Za-z0-9]{8,40}|[0-9a-f]{20}")
_CODE = re.compile(r"[\x21-\x7e]{1,64}")
_LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
_LIMIT = 64 * 1024


class SignInError(RuntimeError):
    """A sign-in GitHub refused or didn't finish. ``code``: ``denied``, ``expired``, ``client`` or ``failed``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class DeviceCode:
    """A code GitHub issued for a sign-in finished on another device."""

    device_code: str
    user_code: str
    verification_uri: str
    expires_in: int
    interval: int


def client() -> dict | None:
    """Row-Bot's GitHub app (``client_id``), or None while it isn't registered."""
    return {"client_id": ROW_BOT_CLIENT_ID} if _CLIENT_ID.fullmatch(ROW_BOT_CLIENT_ID or "") else None


def _http() -> Any:
    from row_bot.providers.transports.cancellable_http import cancellable_http_client
    return cancellable_http_client(timeout=TIMEOUT, follow_redirects=False)


def _answer(response: Any) -> dict:
    if len(response.content) > _LIMIT:
        return {}
    try:
        value = response.json()
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _refused(answer: dict) -> SignInError:
    """Why GitHub refused, from its ``error`` (never its free text in logs)."""
    error = str(answer.get("error") or "")
    if error == "access_denied":
        return SignInError("denied")
    if error in {"expired_token", "token_expired", "incorrect_device_code"}:
        return SignInError("expired")
    if error in {"incorrect_client_credentials", "device_flow_disabled", "unsupported_grant_type"}:
        return SignInError("client")
    return SignInError("failed")


def device_start(found: dict, http: Any) -> DeviceCode:
    """Ask GitHub for a code to enter at github.com/login/device. GitHub out of reach is no code, said as such."""
    import httpx

    try:
        response = http.post(DEVICE_URL, data={"client_id": found["client_id"], "scope": " ".join(SCOPES)},
                             headers={"Accept": "application/json"})
    except (httpx.HTTPError, OSError):
        raise SignInError("failed") from None
    answer = _answer(response)
    if response.status_code != 200 or "error" in answer:
        raise _refused(answer)
    page, lasts, every = answer.get("verification_uri"), answer.get("expires_in"), answer.get("interval", 5)
    if (not isinstance(answer.get("device_code"), str) or not 0 < len(answer["device_code"]) <= 4096
            or not isinstance(answer.get("user_code"), str) or not _CODE.fullmatch(answer["user_code"])
            or not isinstance(page, str) or not page.startswith("https://github.com/") or len(page) > 512
            or type(lasts) is not int or not 0 < lasts <= 3600 or type(every) is not int or not 0 < every <= 60):
        raise SignInError("failed")
    return DeviceCode(answer["device_code"], answer["user_code"], page, lasts, every)


def device_poll(found: dict, code: DeviceCode, http: Any) -> dict | str:
    """The token once the person allowed it, else ``authorization_pending`` or ``slow_down``; raises
    ``SignInError`` when it can't finish (declined, expired). GitHub answers 200 with an ``error`` while it waits."""
    response = http.post(TOKEN_URL, headers={"Accept": "application/json"}, data={
        "client_id": found["client_id"], "device_code": code.device_code, "grant_type": DEVICE_GRANT})
    answer = _answer(response)
    if response.status_code == 200 and isinstance(answer.get("access_token"), str) and "error" not in answer:
        return answer
    if answer.get("error") in {"authorization_pending", "slow_down"}:
        return answer["error"]
    raise _refused(answer)


def finish_sign_in(found: dict, answer: dict, http: Any) -> dict:
    """What a new sign-in keeps: its token, the app it belongs to, its scopes and who signed in (from /user)."""
    token = answer.get("access_token")
    if not isinstance(token, str) or not 0 < len(token) <= 1024:
        raise SignInError("failed")
    response = http.get(USER_URL, headers={"Accept": "application/vnd.github+json",
                                           "Authorization": f"Bearer {token}", "User-Agent": "Row-Bot-GitHub/1.0"})
    me = _answer(response)
    login = str(me.get("login") or "")
    if response.status_code != 200 or not _LOGIN.fullmatch(login):
        raise SignInError("failed")
    return {"token": token, "client_id": found["client_id"], "login": login,
            "name": str(me.get("name") or "")[:256], "scope": str(answer.get("scope") or "")[:512]}


def saved_token() -> str:
    """The signed-in token, or "" (none, or one made with another app than Row-Bot's)."""
    saved = account_tokens.read("github")
    if not saved or not isinstance(saved.get("token"), str):
        return ""
    found = client()
    return saved["token"] if found is not None and saved.get("client_id") == found["client_id"] else ""


def login() -> str:
    """Who signed in ("octocat"), or ""."""
    saved = account_tokens.read("github") or {}
    return str(saved.get("login") or "") if saved_token() else ""
