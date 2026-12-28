"""Sign-ins a sandbox borrows from the Row-Bot that made it (SB4).

A ChatGPT or Grok sign-in renews itself, and a copy that renewed would wear out the person's own. So a
sandbox never holds one: when it needs it, it asks the Row-Bot that started it, on this computer, with the
lending token it was given at start, for a current access token. Only that Row-Bot renews, so the refresh
token never leaves it. Lending ends when that Row-Bot stops, or stops or deletes the sandbox; the sandbox then
says the sign-in is unavailable. A sign-in made inside the sandbox is its own and comes first.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from typing import Any

LENT_ENV = "ROW_BOT_LENT_SIGN_INS"
UNAVAILABLE = ("Sign-in unavailable: this sandbox borrows it from your Row-Bot, which isn't lending it now. "
               "Start the sandbox again from your Row-Bot, or sign in inside it.")
ENDED = ("Sign-in ended: this sandbox borrows it from your Row-Bot, where it needs signing in again. Do that there, "
         "in Settings › Models, or sign in inside this sandbox.")
# A borrowed token is asked for again after this long: well inside the minutes the lender renews it before it ends.
_KEEP_SECONDS = 30.0
_VALUES = ("access_token", "user_id", "account")
_METADATA = ("expires_at", "plan_type", "scopes")
_LOCK = threading.Lock()
_BORROWED: dict[str, tuple[float, dict[str, str], dict[str, Any]]] = {}


class SignInUnavailable(RuntimeError):
    """The Row-Bot that lends this sign-in isn't lending it now."""


def _lending() -> dict[str, Any]:
    try:
        value = json.loads(os.environ.get(LENT_ENV) or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def lent(provider_id: str) -> bool:
    """True in a sandbox the Row-Bot that started it lends this sign-in to."""
    providers = _lending().get("providers")
    return isinstance(providers, list) and provider_id in providers


def _fetch(url: str, token: str, provider_id: str) -> dict[str, Any]:
    request = urllib.request.Request(url, data=json.dumps({"provider_id": provider_id}).encode("utf-8"),
                                     method="POST", headers={"Authorization": f"Bearer {token}",
                                                             "Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=10) as response:
            answer = json.loads(response.read(65536).decode("utf-8"))
    except urllib.error.HTTPError as error:
        if error.code != 409:
            raise
        with error:  # Not lent now, and why.
            answer = json.loads(error.read(65536).decode("utf-8"))
    return answer if isinstance(answer, dict) else {}


def borrow(provider_id: str, *, keep: float = _KEEP_SECONDS) -> tuple[dict[str, str], dict[str, Any]]:
    """The lender's current access token for *provider_id*, with who it's for, and when it ends: never its refresh
    or ID token. One asked for within *keep* seconds is given again. Raises ``SignInUnavailable`` when it isn't lending
    it now."""
    now = time.monotonic()
    with _LOCK:
        kept = _BORROWED.get(provider_id)
        if kept and now - kept[0] < keep:
            return dict(kept[1]), dict(kept[2])
    lending = _lending()
    url, token = str(lending.get("url") or ""), str(lending.get("token") or "")
    answer: dict[str, Any] = {}
    if url.startswith("http://127.0.0.1:") and token:
        try:
            answer = _fetch(url, token, provider_id)
        except (OSError, ValueError, urllib.error.URLError):
            answer = {}
    values, metadata = answer.get("values"), answer.get("metadata")
    if not answer.get("ok") or not isinstance(values, dict) or not isinstance(metadata, dict) \
            or not values.get("access_token"):
        with _LOCK:
            _BORROWED.pop(provider_id, None)
        raise SignInUnavailable(ENDED if answer.get("error") == "sign_in_ended" else UNAVAILABLE)
    clean = {name: str(values.get(name) or "") for name in _VALUES}
    about = {name: metadata[name] for name in _METADATA if name in metadata}
    with _LOCK:
        _BORROWED[provider_id] = (now, clean, about)
    return dict(clean), dict(about)
