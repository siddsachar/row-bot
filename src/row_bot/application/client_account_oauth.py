"""Explicit Google, X and Microsoft (Outlook) account setup over existing OAuth owners.

Any signed-in device may import credentials, check, disconnect and sign in.
The desktop app on this computer signs in through this computer's browser,
which returns to a loopback address here. Another device signs in through
Row-Bot's one approved public HTTPS address: the start returns the provider's
page for that device's browser, and the provider sends it back to
``/api/v1/accounts/{account}/auth/callback``. That route needs no session; a
one-time state (with PKCE, bound to the session that started it, for
``LINK_TTL`` seconds) finds the waiting sign-in. Without exactly one such
address only the desktop app can sign in. Tokens go to the keychain only.

Microsoft's own app registration is a public client (``microsoft_account``): the desktop app here signs in
with PKCE and a loopback address; any other device signs in with Microsoft's device code, entered at
microsoft.com/devicelogin, so it needs no public address.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import logging
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer
import re
import socket
import threading
from threading import Event, RLock, Thread
import time
from typing import Any, Callable, Iterable
from urllib.parse import parse_qs, urlencode, urlparse
from uuid import UUID

from row_bot import account_tokens, github_sign_in, google_mcp, microsoft_account
from row_bot.application.client_platform import ClientPlatformError

logger = logging.getLogger(__name__)
_LOCK = RLock()
_JOBS: dict[str, dict[str, Any]] = {}
_ACTIVE: set[str] = set()
_NAMES = {"google": "Google", "x": "X", "microsoft": "Microsoft", "github": "GitHub"}
# The sign-ins made with a code entered on the provider's own page (RFC 8628), and who runs them.
_DEVICE_FLOWS = {"microsoft": microsoft_account, "github": github_sign_in}
CALLBACK_PATH = "/api/v1/accounts/{account}/auth/callback"
LINK_TTL = 300  # Seconds a sign-in through Row-Bot's public address waits for its callback.
LOOPBACK_TTL = 300  # Seconds a sign-in on this computer waits for the browser to come back.
GOOGLE_AUTH_URI = "https://accounts.google.com/o/oauth2/auth"
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
# Where Google sends another device's browser after a sign-in with a Desktop app client (EC-G3): a loopback address
# that doesn't load there, which the person pastes back into Row-Bot. Google lets a Desktop client return to
# http://127.0.0.1 on any port, so no public address or redirect list is needed; each sign-in gets its own port, the
# form Google documents.
GOOGLE_PASTE_PATH = "/api/v1/accounts/google/auth/callback"


def google_paste_callback() -> str:
    """A pasted sign-in's own loopback address: a random port in the dynamic range."""
    return f"http://127.0.0.1:{49152 + secrets.randbelow(16384)}{GOOGLE_PASTE_PATH}"
# A client pasted from Google's Quick setup (its Client ID and Client secret), not a downloaded file.
_GOOGLE_CLIENT_ID = re.compile(r"[0-9]{4,30}-[a-z0-9]{8,64}\.apps\.googleusercontent\.com")
_GOOGLE_CLIENT_SECRET = re.compile(r"[A-Za-z0-9_-]{8,128}")


@dataclass(frozen=True)
class Device:
    """Where an account action comes from: the desktop app on this computer or
    not, and the approved public origins its request reached Row-Bot through."""

    on_this_computer: bool = True
    public_origins: tuple[str, ...] = ()


def _account(account: str) -> str:
    if account not in _NAMES:
        raise ClientPlatformError("invalid_account_command")
    return account


def public_callback_origin(public_origins: Iterable[str]) -> str | None:
    """Row-Bot's one approved public HTTPS origin, for a sign-in's way back; None without exactly one."""
    from row_bot.access.config import canonical_origin

    try:
        origins = {canonical_origin(value) for value in public_origins if str(value).startswith("https://")}
    except ValueError:
        return None
    return origins.pop() if len(origins) == 1 else None


def public_callback(account: str, public_origins: Iterable[str]) -> str | None:
    """The account's callback at Row-Bot's one approved public HTTPS origin; None without exactly one."""
    origin = public_callback_origin(public_origins)
    return origin + CALLBACK_PATH.format(account=_account(account)) if origin else None


def _google_kind(client: dict | None) -> str:
    """A saved Google client's type: ``installed`` (Desktop app), ``web`` (Web application) or ``""``."""
    if isinstance(client, dict):
        for kind in ("web", "installed"):
            if isinstance(client.get(kind), dict):
                return kind
    return ""


def sign_in_route(account: str, device: Device) -> dict[str, str | None]:
    """How a sign-in started from this device works; nothing is contacted.

    ``this_computer``: the desktop app here, through this computer's browser and
    a loopback address (X, or a Google Desktop app client). ``link``: this
    device's browser, returning to Row-Bot's public address (X, or a Google Web
    application client that lists it). ``paste``: another device's browser with
    a Google Desktop app client, ending on a loopback address the person pastes
    back. ``unavailable`` names its blocker.
    ``callback_url`` is the public address the provider must list, when one applies. Microsoft signs in
    from another device with a code (``device``), which needs no public address.
    """
    if _account(account) == "microsoft":
        return {"sign_in": "this_computer" if device.on_this_computer else "device", "sign_in_blocker": None,
                "callback_url": None}
    if account == "github":  # Always GitHub's code, on this computer too: its OAuth app keeps no secret (GH1).
        return {"sign_in": "device", "sign_in_blocker": None, "callback_url": None}
    callback = public_callback(account, device.public_origins)
    client = account_tokens.google_client() if account == "google" else None
    kind = _google_kind(client)
    redirects = client["web"].get("redirect_uris") if kind == "web" else None
    if device.on_this_computer and kind != "web":
        sign_in, blocker = "this_computer", None
    elif account == "google" and kind != "web":
        # A Desktop app client (or none yet): another device pastes back the address its browser ends on (EC-G3),
        # so no public address or Web application client is needed.
        sign_in, blocker = "paste", None
    elif callback is None:
        sign_in, blocker = "unavailable", "public_address_required"
    elif kind == "web" and not (isinstance(redirects, list) and callback in redirects):
        sign_in, blocker = "unavailable", "redirect_not_listed"
    else:
        sign_in, blocker = "link", None
    return {"sign_in": sign_in, "sign_in_blocker": blocker,
            "callback_url": callback if sign_in not in {"this_computer", "paste"} else None}


def sign_in_routes(device: Device) -> dict[str, dict[str, str | None]]:
    """Each account's sign-in route for this device (Settings › Apps)."""
    return {account: sign_in_route(account, device) for account in _NAMES}


def read_account_auth(*, account: str, device: Device = Device()) -> dict[str, Any]:
    """Read the keychain's saved sign-in and remembered checks only; no provider or refresh call."""
    _account(account)
    app = None
    accounts: list[Any] = []
    if account == "google":
        from row_bot import google_accounts

        configured = account_tokens.google_client() is not None
        accounts = google_accounts.listed()
        # Every account's sign-in, and the list: adding, removing or changing the default changes the revision.
        signed_in = "|".join(f"{item.subject}:{account_tokens.digest(item.slot)}" for item in accounts)
        state = "not_configured" if not configured else account_tokens.state(account)
        saved = len(accounts)
    elif account == "microsoft":
        configured = microsoft_account.client() is not None
        app = None if not configured else "own" if microsoft_account.own_client() else "row_bot"
        signed_in = account_tokens.digest(account)
        state = microsoft_account.state()  # A sign-in made with another app registration needs a new one.
        saved = int(bool(signed_in))
    elif account == "github":
        configured = github_sign_in.client() is not None
        app = "row_bot" if configured else None
        signed_in = account_tokens.digest(account)
        # A sign-in made with another app than Row-Bot's (or before it was registered) isn't used.
        state = (account_tokens.state(account) if github_sign_in.saved_token()
                 else "not_authenticated" if not configured or not signed_in else "invalid")
        saved = int(bool(signed_in))
    else:
        from row_bot import x_accounts
        from row_bot.api_keys import get_key
        configured = bool(get_key("X_CLIENT_ID") and get_key("X_CLIENT_SECRET"))
        signed_in = x_accounts.digest()  # Every connected X account's sign-in, and the list.
        state = "not_configured" if not configured else x_accounts.overall_state()
        saved = len(x_accounts.summaries())
    revision = hashlib.sha256(json.dumps({
        "account": account, "configured": configured, "token": signed_in,
        "client": account_tokens.digest(account + "_client") if account in {"google", "microsoft"} else None,
    }, sort_keys=True).encode()).hexdigest()
    route = sign_in_route(account, device)  # Differs by device, so the revision leaves it out.
    return {
        "schema_version": 1, "account": account, "revision": revision,
        "configured": configured, "state": state,
        "token_files": saved,  # Saved sign-ins (in the keychain); the name predates that.
        "sign_in": route["sign_in"], "sign_in_blocker": route["sign_in_blocker"],
        # Who is signed in, for the account's row ("you@yourdomain.com", GitHub's login).
        "address": ((microsoft_account.address() if account == "microsoft" else account_tokens.google_address()
                     if account == "google" else github_sign_in.login() if account == "github" else "")
                    or None) if signed_in else None,
        # Which Microsoft app Outlook signs in with: Row-Bot's, or the person's own (Microsoft's only).
        "app": app,
        # When Google said this sign-in ends (a client in Testing); None when it said nothing.
        "sign_in_ends_at": account_tokens.google_sign_in_ends_at() if account == "google" and signed_in else None,
        # The Google products the sign-in allows, in Google's order.
        "products": [key for key in google_mcp.PRODUCTS if key in account_tokens.google_granted()]
        if account == "google" and signed_in else [],
        # Every connected Google account, the default first (one with one account).
        "google_accounts": [_google_account(item) for item in accounts],
    }


def _google_account(item: Any) -> dict[str, Any]:
    granted = account_tokens.google_granted(item.slot)
    return {"id": item.subject, "address": item.address or None, "default": item.default,
            "state": account_tokens.state(item.slot),
            "products": [key for key in google_mcp.PRODUCTS if key in granted]}


def _install_microsoft_client(raw: str) -> None:
    """The person's own Microsoft app registration: its Application (client) ID and, optionally, its tenant."""
    try:
        given = json.loads(raw) if raw and len(raw) <= 4096 else None
        if not isinstance(given, dict) or set(given) - {"client_id", "tenant"}:
            raise ValueError
        microsoft_account.save_client(str(given.get("client_id") or ""), str(given.get("tenant") or ""))
    except (ValueError, TypeError):
        raise ClientPlatformError("account_microsoft_app_invalid") from None
    except account_tokens.AccountTokenError:
        raise ClientPlatformError("account_secure_storage_unavailable") from None


def _pasted_google_client(parsed: Any) -> dict | None:
    """A client pasted as its Client ID and Client secret (Google's Quick setup shows them), as the Desktop app
    client file Google would have given: it signs in here through a loopback address, and from another device by
    pasting back the address the browser ends on (EC-G3). A Web application client comes as its file. None when
    it isn't a pasted client; raises for one that can't be Google's."""
    if not isinstance(parsed, dict) or set(parsed) != {"client_id", "client_secret"}:
        return None
    client_id, client_secret = (str(parsed.get(key) or "").strip() for key in ("client_id", "client_secret"))
    if not _GOOGLE_CLIENT_ID.fullmatch(client_id) or not _GOOGLE_CLIENT_SECRET.fullmatch(client_secret):
        raise ClientPlatformError("account_credentials_invalid")
    return {"installed": {"client_id": client_id, "client_secret": client_secret, "auth_uri": GOOGLE_AUTH_URI,
                          "token_uri": GOOGLE_TOKEN_URI, "redirect_uris": ["http://localhost"]}}


def _install_google_credentials(raw: str, device: Device) -> None:
    if not raw or len(raw.encode("utf-8")) > 65536:
        raise ClientPlatformError("account_credentials_invalid")
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise ClientPlatformError("account_credentials_invalid") from None
    pasted = _pasted_google_client(parsed)
    if pasted is not None:
        parsed = pasted
    try:
        kinds = [kind for kind in ("installed", "web") if kind in parsed]
        if len(kinds) != 1:
            raise ValueError
        kind = kinds[0]
        client = parsed[kind]
        if not isinstance(client, dict) or any(not isinstance(client.get(key), str) or not client[key] for key in (
            "client_id", "client_secret", "auth_uri", "token_uri",
        )):
            raise ValueError
        auth = urlparse(client["auth_uri"])
        token = urlparse(client["token_uri"])
        # Google's own hosts only; older client files name the token endpoint on accounts.google.com. No
        # backslash, user or port: parsers disagree about where such an address goes.
        if (auth.scheme != "https" or auth.hostname != "accounts.google.com" or token.scheme != "https"
                or token.hostname not in {"oauth2.googleapis.com", "accounts.google.com"}
                or any(ch in client[key] for key in ("auth_uri", "token_uri") for ch in ("\\", "@"))
                or any(part.port is not None or part.username is not None for part in (auth, token))):
            raise ValueError
        # What is saved names Google's current endpoints, whatever the file spelled.
        client.update(auth_uri=GOOGLE_AUTH_URI, token_uri=GOOGLE_TOKEN_URI)
        redirects = client.get("redirect_uris")
        if kind == "installed" and (not isinstance(redirects, list) or not any(
            isinstance(value, str) and value in {"http://localhost", "http://127.0.0.1"}
            for value in redirects
        )):
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise ClientPlatformError("account_credentials_invalid") from None
    if kind == "web":
        # A Web application client returns only to the addresses it lists: Row-Bot's public one must be there.
        callback = public_callback("google", device.public_origins)
        if callback is None:
            raise ClientPlatformError("account_callback_unavailable")
        if not isinstance(redirects, list) or callback not in redirects:
            raise ClientPlatformError("account_redirect_mismatch")
    try:
        account_tokens.write("google_client", parsed)  # The client's secret too: keychain only.
    except account_tokens.AccountTokenError:
        raise ClientPlatformError("account_secure_storage_unavailable") from None
    from row_bot.tools import registry
    registry.set_tool_config("gmail", "credentials_path", "")  # Saved by Row-Bot now, not a file of the person's.
    registry.set_tool_config("calendar", "credentials_path", "")


def google_products(asked: Iterable[str] = (), slot: str = "google") -> list[str]:
    """The Google products a sign-in asks for: those the person chose; else those the account's saved sign-in
    allows (the default's unless ``slot`` names another), so signing in again keeps them; else Gmail and Calendar.
    Desktop clients get no incremental consent, so adding a product is one sign-in for all of them."""
    return (google_mcp.chosen(asked) or google_mcp.chosen(account_tokens.google_granted(slot))
            or list(google_mcp.DEFAULT_PRODUCTS))


class SignInRefused(ValueError):
    """A sign-in that finished but isn't kept; the message says why in the person's words."""


def _google_pin(google_account: str, add: bool) -> dict[str, str]:
    """Which Google account a sign-in is for (EC-G4): the one ``google_account`` names, else the default while
    there are several, so signing in again never swaps an account for whichever one the browser is on. Empty when
    adding an account, or with one account (signing in as another replaces it, as it always did)."""
    from row_bot import google_accounts

    accounts = google_accounts.listed()
    if add or not (google_account or len(accounts) > 1):
        return {}
    item = next((item for item in accounts if (item.subject == google_account if google_account else item.default)),
                None)
    if item is None or not (item.subject or item.address):  # An older sign-in that never said who it is.
        return {}
    return {"subject": item.subject, "address": item.address, "label": item.label, "slot": item.slot}


def _hint(pin: dict[str, str]) -> dict[str, str]:
    """Google opens the pinned account's sign-in (``login_hint``) instead of the browser's current one."""
    return {"login_hint": pin["address"]} if pin.get("address") else {}


def _google_scope(job: dict[str, Any]) -> str:
    return " ".join((*account_tokens.GOOGLE_IDENTITY, *google_mcp.scopes_for(job.get("products") or google_products())))


def _google_flow(job: dict[str, Any]) -> dict:
    """Sign in to Google in this computer's browser: PKCE, returning to a loopback address that accepts only this
    sign-in's one-time state. The address may also be pasted into this computer's browser from another device's,
    once that device's page fails to load it. Returns the sign-in to keep; raises when it didn't finish."""
    found = account_tokens.google_client()
    client = (found or {}).get("installed")
    if not isinstance(client, dict):
        raise ClientPlatformError("account_credentials_required")
    client = {"client_id": str(client.get("client_id") or ""), "client_secret": str(client.get("client_secret") or "")}
    verifier, challenge = microsoft_account.pkce()
    state = secrets.token_urlsafe(32)

    def page(redirect: str) -> str:
        return GOOGLE_AUTH_URI + "?" + urlencode({
            "response_type": "code", "client_id": client["client_id"], "redirect_uri": redirect,
            "scope": _google_scope(job), "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256",
            "access_type": "offline", "prompt": _google_prompt(job.get("add_account", False)),
            **_hint(job.get("pin") or {}),
        })

    answer, redirect = _loopback(job, state, page, host="127.0.0.1", name="Google")
    if not answer.get("code"):
        raise PermissionError("Google didn't allow the sign-in")
    link = {"client": client, "redirect_uri": redirect, "verifier": verifier, "scope": _google_scope(job)}
    with _token_client() as http:
        return _google_tokens(link, answer["code"], http)


def _google_prompt(add: bool) -> str:
    """A refresh token every time (the sign-in lasts); adding an account also shows Google's account chooser, so
    the browser's signed-in account isn't taken without asking."""
    return "select_account consent" if add else "consent"


def _open_browser(url: str) -> None:
    import webbrowser
    webbrowser.open(url)


class _Loopback6(HTTPServer):
    address_family = socket.AF_INET6


_AADSTS = re.compile(r"AADSTS(\d{4,6})")
_ADMIN_CONSENT = {65001, 65004, 90094, 90095}  # Microsoft's codes for "an admin must approve this app".


def _loopback(job: dict[str, Any], state: str, page: Callable[[str], str], *, host: str,
              name: str) -> tuple[dict[str, Any], str]:
    """Open the provider's page in this computer's browser and wait for it to return to a loopback address on a
    port chosen for this sign-in, with this sign-in's one-time state. Returns what came back (``code``, and
    Microsoft's ``codes``) and the redirect address used; raises when stopped or out of time."""
    arrived, answer = Event(), {}

    class Callback(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 -- http.server's name
            parsed = urlparse(self.path)
            query = {key: values[0] for key, values in parse_qs(parsed.query).items() if len(values) == 1}
            given = str(query.get("state") or "")
            if parsed.path != "/" or arrived.is_set() or not hmac.compare_digest(given.encode(), state.encode()):
                self._say(400, "This isn't Row-Bot's current sign-in. Return to Row-Bot and sign in again.")
                return
            answer.update(code=str(query.get("code") or "")[:4096],
                          codes=_AADSTS.findall(str(query.get("error_description") or ""))[:4])
            arrived.set()
            self._say(200, f"Row-Bot is finishing signing in to {name}. You can close this tab." if answer["code"]
                      else f"{name} didn't allow the sign-in. Return to Row-Bot to try again.")

        def _say(self, status: int, text: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(text.encode("utf-8"))

        def log_message(self, *_: Any) -> None:
            pass  # The address holds the code: never logged.

    # Loopback only, on a port chosen for this sign-in. "localhost" may mean either loopback address, so the
    # same port listens on both where it can; Google asks for 127.0.0.1 itself.
    servers = [HTTPServer(("127.0.0.1", 0), Callback)]
    if host == "localhost":
        try:
            servers.append(_Loopback6(("::1", servers[0].server_address[1]), Callback))
        except OSError:
            pass  # No IPv6 loopback here: a browser goes on to 127.0.0.1.
    redirect = f"http://{host}:{servers[0].server_address[1]}"  # Any port is allowed on a loopback address.
    for server in servers:
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True,
                         name=f"row-bot-{name.lower()}-callback").start()
    try:
        _open_browser(page(redirect))
        deadline = time.monotonic() + LOOPBACK_TTL
        while not arrived.wait(0.2):
            if job["stop"].is_set() or time.monotonic() >= deadline:
                raise InterruptedError("the sign-in was stopped or ran out of time")
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()
    return answer, redirect


def _microsoft_flow(job: dict[str, Any]) -> dict:
    """Sign in to Microsoft in this computer's browser: PKCE, returning to a loopback address that accepts
    only this sign-in's one-time state. Returns what the sign-in keeps; raises when it didn't finish."""
    found = microsoft_account.client()
    if found is None:
        raise ClientPlatformError("account_credentials_required")
    verifier, challenge = microsoft_account.pkce()
    state = secrets.token_urlsafe(32)
    answer, redirect = _loopback(job, state, lambda to: microsoft_account.authorize_url(found, to, state, challenge),
                                 host="localhost", name="Outlook")
    if not answer.get("code"):
        codes = {int(code) for code in answer.get("codes") or []}
        raise microsoft_account.SignInError("admin_consent" if codes & _ADMIN_CONSENT else "denied")
    with microsoft_account._http() as http:
        token = microsoft_account.exchange(found, answer["code"], redirect, verifier, http)
        return microsoft_account.finish_sign_in(found, token, http)


def _x_flow() -> bytes:
    from row_bot.api_keys import get_key
    from row_bot.tools.x_tool import _run_oauth_flow

    token = _run_oauth_flow(get_key("X_CLIENT_ID"), get_key("X_CLIENT_SECRET"))
    return json.dumps(token, separators=(",", ":")).encode()


def _client(account: str, *, paste: bool = False) -> dict[str, str]:
    """The OAuth client a sign-in from another device uses: Google's Web application client (or, for a pasted
    address, its Desktop app client) or X's app."""
    if account == "google":
        web = (account_tokens.google_client() or {}).get("installed" if paste else "web") or {}
        return {"client_id": str(web.get("client_id") or ""), "client_secret": str(web.get("client_secret") or "")}
    from row_bot.api_keys import get_key
    return {"client_id": get_key("X_CLIENT_ID") or "", "client_secret": get_key("X_CLIENT_SECRET") or ""}


def _token_client() -> Any:
    import httpx
    return httpx.Client(timeout=15, follow_redirects=False)


def _link(account: str, callback: str, products: Iterable[str] = (), add: bool = False,
          pin: dict[str, str] | None = None, paste: bool = False) -> tuple[dict[str, Any], str]:
    """A sign-in for this device's browser: what its callback (or its pasted address) needs, and the provider's
    page."""
    client = _client(account, paste=paste)
    if not client["client_id"] or not client["client_secret"]:
        raise ClientPlatformError("account_credentials_required")
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    state = secrets.token_urlsafe(32)
    if account == "google":
        url = GOOGLE_AUTH_URI + "?" + urlencode({
            "response_type": "code", "client_id": client["client_id"], "redirect_uri": callback,
            "scope": _google_scope({"products": list(products)}), "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256",
            "access_type": "offline", "prompt": _google_prompt(add), **_hint(pin or {}),
        })
    else:
        from row_bot.tools.x_tool import _authorization_url
        url = _authorization_url(client["client_id"], callback, state, challenge)
    return {"state": state, "verifier": verifier, "redirect_uri": callback, "client": client,
            "scope": _google_scope({"products": list(products)}) if account == "google" else "",
            "created": time.monotonic(), "used": False, "paste": paste}, url


def _google_tokens(link: dict[str, Any], code: str, http: Any) -> dict[str, Any]:
    from google.oauth2.credentials import Credentials

    client = link["client"]
    response = http.post(GOOGLE_TOKEN_URI, data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": link["redirect_uri"],
        "client_id": client["client_id"], "client_secret": client["client_secret"], "code_verifier": link["verifier"],
    }, headers={"Accept": "application/json"})
    response.raise_for_status()
    payload = response.json()

    granted = str(payload.get("scope") or link.get("scope") or "").split()
    # A refresh token and at least one product's access: Google lets the person untick any of them.
    if (not payload.get("access_token") or not payload.get("refresh_token")
            or not google_mcp.granted_products(granted)):
        raise ValueError("incomplete Google grant")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    expiry = now + timedelta(seconds=int(payload.get("expires_in") or 3600))
    credentials = Credentials(token=payload["access_token"], refresh_token=payload["refresh_token"],
                              token_uri=GOOGLE_TOKEN_URI, client_id=client["client_id"],
                              client_secret=client["client_secret"], scopes=granted, expiry=expiry)
    kept = json.loads(credentials.to_json())
    lasts = payload.get("refresh_token_expires_in")
    if isinstance(lasts, int) and not isinstance(lasts, bool) and 0 < lasts <= 400 * 86400:
        kept[account_tokens.GOOGLE_ENDS] = (now + timedelta(seconds=lasts)).isoformat() + "Z"
    if address := account_tokens.id_token_email(payload.get("id_token")):
        kept[account_tokens.GOOGLE_ADDRESS] = address
    if subject := account_tokens.id_token_subject(payload.get("id_token")):
        kept[account_tokens.GOOGLE_SUBJECT] = subject  # Which account it is, so several can be told apart (EC-G4).
    return kept


def _x_tokens(link: dict[str, Any], code: str, http: Any) -> dict[str, Any]:
    from row_bot.tools.x_tool import _exchange_code

    client = link["client"]
    return _exchange_code(client["client_id"], client["client_secret"], code, link["redirect_uri"],
                          link["verifier"], http=http)


def _x_listed(account_id: str) -> bool:
    """Whether an X account (its ID; "" for the sign-in from before 5.3) is there to remove."""
    from row_bot import x_accounts

    return any(row["id"] == account_id for row in x_accounts.summaries())


def _receipt(command_id: str, account: str, action: str, phase: str, message: str, *,
             device: Device = Device(), authorization_url: str | None = None,
             code: dict[str, Any] | None = None) -> dict[str, Any]:
    receipt = {
        "schema_version": 1, "command_id": command_id, "account": account,
        "action": action, "phase": phase, "message": message[:256],
        "snapshot": read_account_auth(account=account, device=device),
        "authorization_url": authorization_url,
    }
    if code is not None and phase == "running":
        # The code to enter on Microsoft's page, and how long it still works (never the device code itself).
        receipt["device_code"] = {"user_code": code["user_code"], "verification_uri": code["verification_uri"],
                                  "verification_uri_complete": ""}
        receipt["expires_in"] = max(0, int(code["deadline"] - time.monotonic()))
    return receipt


def _expire() -> None:
    """Settle each sign-in through the public address whose callback never came (holding ``_LOCK``)."""
    now = time.monotonic()
    for job in _JOBS.values():
        link = job.get("link")
        if (link and not link["used"] and job["receipt"] and job["receipt"]["phase"] == "running"
                and now - link["created"] >= LINK_TTL):
            link["used"] = True
            try:
                job["receipt"] = _receipt(job["command_id"], job["account"], "start", "failed",
                                          "Sign-in expired. Existing tokens were kept. Start it again from this account.",
                                          device=job["device"])
            finally:
                _ACTIVE.discard(job["account"])


# What an account's setup reviews (Google's: "Gmail and Calendar. Sending and changes always ask
# first."): its first sign-in turns that access on, so the account reads Connected, not Off (F29).
# A sign-in that replaces one keeps the switches as the person left them.
_REVIEWED_ACCESS = {"google": ("gmail", "calendar", "google_drive", "google_docs", "google_sheets", "google_tasks"),
                    "microsoft": ("outlook_mail", "outlook_calendar"),
                    "x": ("x",)}


_MICROSOFT_FAILED = {
    "admin_consent": "Your organisation lets only an admin approve new apps. Ask your Microsoft 365 admin (or "
                     "GoDaddy) to grant admin consent to Row-Bot, then sign in again.",
    "denied": "Microsoft didn't allow the sign-in. Your existing sign-in was kept.",
    "expired": "The code ran out before it was used. Sign in again for a new one.",
    "scopes": "Microsoft didn't grant all of Mail and Calendar. Check the app's API permissions (step 4), then "
              "sign in again.",
    "client": "Microsoft doesn't accept this app for that sign-in. Check its Application (client) ID, and for a "
              "code, Allow public client flows (step 3).",
}


_GITHUB_FAILED = {
    "denied": "GitHub didn't allow the sign-in. Your existing sign-in was kept.",
    "expired": "The code ran out before it was used. Sign in again for a new one.",
    "client": "GitHub doesn't accept Row-Bot's app for a sign-in with a code right now. Try again later, or use a "
              "token or the GitHub CLI.",
}


def _failed_message(account: str, error: BaseException | None) -> str:
    if account == "microsoft" and isinstance(error, microsoft_account.SignInError) and error.code in _MICROSOFT_FAILED:
        return _MICROSOFT_FAILED[error.code]
    if account == "github" and isinstance(error, github_sign_in.SignInError) and error.code in _GITHUB_FAILED:
        return _GITHUB_FAILED[error.code]
    if isinstance(error, SignInRefused):
        return str(error)
    return "Authentication failed. Existing tokens were kept. Retry from this account."


def _save_sign_in(account: str, token: dict, *, add: bool = False, pin: dict[str, str] | None = None) -> str:
    """Keep a new sign-in (keychain only; a failure keeps the old one) and say what was saved. ``add``: a Google
    sign-in for another account is added beside the others (EC-G4) instead of replacing the default's; ``pin``:
    the Google account it is for, and one that comes back as another account is refused, nothing kept."""
    from row_bot.application.client_diagnosis import recheck_account

    if account == "x":
        from row_bot import x_accounts

        # Its own account, named by X (``/2/users/me``): a new one is added, one already there is replaced.
        first = not x_accounts.listed()
        handle = x_accounts.add(token).handle
        if first:  # X's first sign-in turns on the access its setup reviewed, as Google's does (F30).
            _turn_on(account)
        message = f"Connected {handle} on X."
    elif account == "google":
        from row_bot import google_accounts

        if pin:
            subject = str(token.get(account_tokens.GOOGLE_SUBJECT) or "")
            address = str(token.get(account_tokens.GOOGLE_ADDRESS) or "")
            if (subject != pin["subject"]) if pin["subject"] else (address.lower() != pin["address"].lower()):
                raise SignInRefused(f"You signed in as {address or 'another Google account'}, not {pin['label']}, "
                                    f"so nothing changed. Sign in as {pin['label']}, or add the other account.")
        before = google_accounts.listed()
        allowed = set().union(*(account_tokens.google_granted(item.slot) for item in before))
        try:
            saved = google_accounts.save(token, add=add)
        except google_accounts.GoogleAccountChoice as error:
            raise SignInRefused(str(error)) from None
        account_tokens.record_check(saved.slot, "valid")  # Google has just issued it.
        # What it newly allows is turned on; what an account already allowed keeps the person's switches.
        _turn_on(account, keep=allowed, granted=account_tokens.google_granted(saved.slot))
        if {item.subject for item in before} != {item.subject for item in google_accounts.listed()}:
            google_accounts.changed()  # The tools name the accounts while there are several.
        added = add and not saved.default
        message = (f"Added {saved.label}." if added else
                   f"Signed in as {saved.address}." if saved.address else "Signed in.")
    else:
        first = account_tokens.read(account) is None
        before = account_tokens.google_granted() if account == "google" and not first else set()
        account_tokens.write(account, token)  # Keychain only; a failure keeps the old sign-in.
        account_tokens.record_check(account, "valid")  # The provider has just issued it.
        if account == "github":
            from row_bot import github_account

            github_account.remember_sign_in(token["login"])  # The token in use from now on; GitHub just named it.
        if first or account == "google":
            _turn_on(account, keep=before)
        who = token.get(account_tokens.GOOGLE_ADDRESS if account == "google" else "address")
        message = f"Signed in as {who}." if isinstance(who, str) and who else "Signed in."
    recheck_account(account)  # Monitor's kept check of this sign-in follows at once, not at the next diagnosis.
    return message


def _google_listed(subject: str, *, other: bool) -> bool:
    """Whether ``subject`` is a connected Google account ("" is the default); ``other``: and not the default."""
    from row_bot import google_accounts
    accounts = google_accounts.listed()
    if not subject:
        return bool(accounts) and not other
    return any(item.subject == subject and not (other and item.default) for item in accounts)


def _google_others() -> bool:
    """Whether a Google disconnect leaves other accounts signed in."""
    from row_bot import google_accounts
    return google_accounts.several()


def _turn_on(account: str, keep: set[str] = frozenset(), granted: set[str] | None = None) -> None:
    """Turn on what a sign-in newly allows. ``keep``: what the sign-in it replaced already allowed, whose switches
    stay as the person left them; a Google product added by this sign-in (``granted``, the default account's when
    not given) is turned on, as the person just chose it."""
    from row_bot.tools import registry
    if account == "google" and granted is None:
        granted = account_tokens.google_granted()
    for tool in _REVIEWED_ACCESS.get(account, ()):
        if (granted is not None and tool not in granted) or tool in keep:
            continue  # Google let the person untick it (off until they allow it), or the person's own switch.
        try:
            registry.set_enabled(tool, True)
        except Exception:
            logger.warning("Couldn't turn on %s after signing in to %s", tool, account, exc_info=True)


def _finish_auth(job_key: str) -> None:
    with _LOCK:
        job = _JOBS.get(job_key)
    if not job:
        return
    account = job["account"]
    command_id = job["command_id"]
    try:
        if account == "microsoft":
            token = _microsoft_flow(job)
        elif account == "google":
            token = _google_flow(job)
        else:
            token = json.loads(_x_flow())
        with _LOCK:
            cancelled = job["cancelled"]
            if not cancelled:
                job["validate"]()
                saved = _save_sign_in(account, token, add=job.get("add_account", False), pin=job.get("pin"))
        phase = "cancelled" if cancelled else "completed"
        message = "Sign-in stopped." if cancelled else saved
    except Exception as error:
        with _LOCK:
            cancelled = job["cancelled"]
        phase = "cancelled" if cancelled else "failed"
        message = "Sign-in stopped." if cancelled else _failed_message(account, error)
        logger.info("A %s sign-in did not finish (%s)", _NAMES[account], getattr(error, "code", type(error).__name__))
    with _LOCK:
        try:
            job["receipt"] = _receipt(command_id, account, "start", phase, message, device=job["device"])
        finally:
            _ACTIVE.discard(account)


def _pause(job: dict[str, Any], seconds: float) -> None:
    """Wait between asks for a device code's answer; a cancel ends the wait at once."""
    job["stop"].wait(seconds)


def _finish_device(job_key: str) -> None:
    """Ask the provider (Microsoft or GitHub), as often as it allows, until the person entered the code and allowed
    it on their device, declined, or the code ran out."""
    with _LOCK:
        job = _JOBS.get(job_key)
    if not job:
        return
    account = job["account"]
    flow = _DEVICE_FLOWS[account]
    code, found = job["device_code"], job["client"]
    every, phase, message = code["start"].interval, "failed", _failed_message(account, None)
    try:
        with flow._http() as http:
            while True:
                _pause(job, every)
                if job["cancelled"]:
                    raise InterruptedError
                if time.monotonic() >= code["deadline"]:
                    raise flow.SignInError("expired")
                answer = flow.device_poll(found, code["start"], http)
                if answer == "slow_down":
                    every = min(every + 5, 60)
                if isinstance(answer, dict):
                    break
            token = flow.finish_sign_in(found, answer, http)
        with _LOCK:
            if job["cancelled"]:
                raise InterruptedError
            if flow.client() != found:
                raise ValueError("the app registration changed during the sign-in")
            job["validate"]()
            message = _save_sign_in(account, token)
        phase = "completed"
        if account == "github":
            message = f"Signed in to GitHub as {token['login']}."
    except Exception as error:
        message = _failed_message(account, error)
        logger.info("A %s sign-in with a code did not finish (%s)", _NAMES[account],
                    getattr(error, "code", type(error).__name__))
    with _LOCK:
        if job["cancelled"] and phase != "completed":
            phase, message = "cancelled", "Sign-in stopped."
        try:
            if job["receipt"]["phase"] == "running":
                job["receipt"] = _receipt(job["command_id"], account, "start", phase, message, device=job["device"])
        finally:
            _ACTIVE.discard(account)


def execute_account_auth(
    *, owner_id: str, command_id: str, account: str, action: str,
    expected_revision: str, confirmed: bool = False, credentials_json: str = "",
    validate: Callable[[], None] = lambda: None, device: Device = Device(), x_account: str = "",
    products: Iterable[str] = (), keep_memories: bool = False, add_account: bool = False, google_account: str = "",
) -> dict[str, Any]:
    """Accept an exact one-shot account action; OAuth runs in a background job or waits for its callback.

    X has several accounts: ``start`` adds one (or signs one in again), ``disconnect`` removes the one
    ``x_account`` names (its numeric ID; "" for the sign-in from before 5.3 not yet named) and leaves
    the others, and ``check`` checks them all. Google's ``start`` signs in for ``products`` (``google_products``),
    adding another account with ``add_account``, or signing in again as the account ``google_account`` names
    (``_google_pin``); its ``disconnect``, ``check`` and ``make_default`` act on the account ``google_account``
    names (its ID; "" is the default account).
    """
    try:
        if str(UUID(command_id)) != command_id:
            raise ValueError
    except ValueError:
        raise ClientPlatformError("invalid_account_command") from None
    if action not in {"import_credentials", "check", "start", "disconnect", "make_default"} or account not in _NAMES:
        raise ClientPlatformError("invalid_account_command")
    key = f"{owner_id}:{command_id}"
    with _LOCK:
        _expire()
        prior = _JOBS.get(key)
        if prior:
            if (prior["account"] != account or prior["action"] != action
                    or prior["expected_revision"] != expected_revision or prior.get("x_account", "") != x_account
                    or prior.get("add_account", False) != add_account
                    or prior.get("google_account", "") != google_account):
                raise ClientPlatformError("account_command_conflict")
            return prior["receipt"]
        if account in _ACTIVE:
            raise ClientPlatformError("account_busy")
        current = read_account_auth(account=account, device=device)
        if current["revision"] != expected_revision:
            raise ClientPlatformError("account_changed")
        if action == "start" and not current["configured"]:
            raise ClientPlatformError("account_credentials_required")
        if action == "start" and current["sign_in"] == "unavailable":
            raise ClientPlatformError("account_callback_unavailable" if current["sign_in_blocker"] == "public_address_required"
                                      else "account_redirect_mismatch")
        if action == "disconnect" and not confirmed:
            raise ClientPlatformError("account_confirmation_required")
        if action == "import_credentials" and account not in {"google", "microsoft"}:
            raise ClientPlatformError("invalid_account_command")
        if products and (account != "google" or action != "start"):
            raise ClientPlatformError("invalid_account_command")
        if keep_memories and (account != "google" or action != "disconnect"):
            raise ClientPlatformError("invalid_account_command")
        if x_account and (account != "x" or action != "disconnect" or not x_account.isdigit()):
            raise ClientPlatformError("invalid_account_command")
        if account == "x" and action == "disconnect" and not _x_listed(x_account):
            raise ClientPlatformError("account_changed")
        if add_account and (account != "google" or action != "start"):
            raise ClientPlatformError("invalid_account_command")
        if (google_account or action == "make_default") and (
                account != "google" or action not in {"start", "disconnect", "check", "make_default"}
                or (add_account and google_account)):
            raise ClientPlatformError("invalid_account_command")
        if account == "google" and (google_account or action == "make_default") and not _google_listed(
                google_account, other=action == "make_default"):
            raise ClientPlatformError("account_changed")
        _ACTIVE.add(account)
        if len(_JOBS) >= 64:
            finished = next((item for item, value in _JOBS.items() if value["receipt"] and value["receipt"]["phase"] not in {"running", "cancel_requested"}), None)
            if finished:
                _JOBS.pop(finished)
        job = {"owner_id": owner_id, "command_id": command_id, "account": account, "action": action,
               "expected_revision": expected_revision, "x_account": x_account, "add_account": add_account,
               "google_account": google_account, "cancelled": False, "receipt": None,
               "validate": validate, "device": device, "stop": Event(),
               "pin": _google_pin(google_account, add_account) if account == "google" and action == "start" else {},
               "products": []}
        if account == "google":
            job["products"] = google_products(products, job["pin"].get("slot", "google"))
        _JOBS[key] = job
    try:
        if action == "start" and current["sign_in"] in {"link", "paste"}:
            paste = current["sign_in"] == "paste"
            callback = google_paste_callback() if paste else public_callback(account, device.public_origins)
            link, url = _link(account, callback, job["products"], add_account, job["pin"], paste=paste)
            with _LOCK:
                job["link"] = link
                job["receipt"] = _receipt(command_id, account, action, "running",
                                          f"Sign in on {_NAMES[account]}'s page, then paste the address your browser "
                                          "ends on." if paste else
                                          f"Waiting for {_NAMES[account]} to send the browser back to Row-Bot.",
                                          device=device, authorization_url=url)
            return job["receipt"]
        if action == "start" and current["sign_in"] == "device":
            # A code entered on the provider's own page on any device: Microsoft's from another device, GitHub's always.
            flow = _DEVICE_FLOWS[account]
            found = flow.client()
            with flow._http() as http:
                start = flow.device_start(found, http)
            with _LOCK:
                job["client"] = found
                job["device_code"] = {"start": start, "user_code": start.user_code,
                                      "verification_uri": start.verification_uri,
                                      "deadline": time.monotonic() + start.expires_in}
                job["receipt"] = _receipt(command_id, account, action, "running",
                                          f"Enter the code on {_NAMES[account]}'s page, then allow access.",
                                          device=device, code=job["device_code"])
            Thread(target=_finish_device, args=(key,), daemon=True, name=f"row-bot-{account}-code").start()
            return job["receipt"]
        if action == "start":
            job["receipt"] = _receipt(command_id, account, action, "running", "Complete sign-in in the browser on this computer.",
                                      device=device)
            Thread(target=_finish_auth, args=(key,), daemon=True, name=f"row-bot-{account}-auth").start()
            return job["receipt"]
        if action == "import_credentials" and account == "microsoft":
            validate()
            _install_microsoft_client(credentials_json)
            phase, message = "completed", "Your Microsoft app is saved."
        elif action == "import_credentials":
            validate()
            _install_google_credentials(credentials_json, device)
            phase, message = "completed", "Google credentials saved locally."
        elif action == "disconnect" and account == "x":
            validate()
            from row_bot import x_accounts
            handle = next((f"@{row['username']}" for row in x_accounts.summaries()
                           if row["id"] == x_account and row["username"]), "The X account")
            x_accounts.remove(x_account)  # Only this one; the others stay signed in.
            from row_bot.hosting import where_row_bot_runs
            phase, message = "completed", (f"{handle} was removed from {where_row_bot_runs()}. X may still list "
                                           "Row-Bot as allowed; you can revoke it there.")
        elif action == "make_default":
            validate()
            from row_bot import google_accounts
            chosen = google_accounts.make_default(google_account)
            google_accounts.changed()
            phase, message = "completed", f"{chosen.label} is now your default Google account."
        elif action == "disconnect" and account == "google" and _google_others():
            validate()
            # One of several Google accounts: only its sign-in goes. Google's data is cleared from what Row-Bot keeps
            # (it comes back from Google when asked), and the memories from this account unless the person kept them.
            from row_bot import google_accounts
            from row_bot.google_content import forget_google_data
            from row_bot.hosting import where_row_bot_runs
            gone = google_accounts.remove(google_account or None)
            google_accounts.changed()
            subject = (gone.subject if gone is not None else google_account) or google_accounts.UNKNOWN_SUBJECT
            removed = forget_google_data(memories=not keep_memories, account=subject)
            label = gone.label if gone is not None else "The Google account"
            phase, message = "completed", (f"{label} was removed from {where_row_bot_runs()}. Google may still list "
                                           "Row-Bot as allowed; you can remove it there.")
            if removed["memories"]:
                message += f" {removed['memories']} {'memory' if removed['memories'] == 1 else 'memories'} from it deleted."
        elif action == "disconnect":
            validate()
            if account == "microsoft":
                microsoft_account.forget()
            elif account == "google":
                from row_bot import google_accounts
                google_accounts.remove(None)
            else:
                account_tokens.delete(account)
            name = {"google": "Google", "microsoft": "Microsoft", "github": "GitHub"}.get(account, account.capitalize())
            from row_bot.hosting import where_row_bot_runs
            phase, message = "completed", (f"Your {name} sign-in was removed from {where_row_bot_runs()}. {name} may "
                                           "still list Row-Bot as allowed; you can remove it there.")
            if account == "github":
                from row_bot import github_account

                github_account.clear_github_caches()  # A pasted token or the GitHub CLI's sign-in is used again.
            if account == "google":
                from row_bot.google_content import forget_google_data

                # Nothing of Google's is kept after it is disconnected (A1); memories too unless the person kept them.
                removed = forget_google_data(memories=not keep_memories)
                if removed["memories"]:
                    message += f" {removed['memories']} {'memory' if removed['memories'] == 1 else 'memories'} from Google deleted."
        else:
            validate()
            # Each check remembers its verdict for Settings › Apps.
            if account == "google":
                from row_bot import google_accounts

                # The account named, else every account (an account's products share one sign-in).
                slots = [item.slot for item in google_accounts.listed()
                         if not google_account or item.subject == google_account] or ["google"]
                statuses = [account_tokens.check_google(slot)[0] for slot in slots]
                if statuses[0] in {"valid", "refreshed"}:
                    from row_bot import google_mcp

                    google_mcp.check_servers(account_tokens.google_granted(slots[0]))  # Which servers are off, per row.
            elif account == "microsoft":
                statuses = [microsoft_account.check()[0]]  # Outlook's mail and calendar share one sign-in.
            elif account == "github":
                from row_bot import github_account

                checked = github_account.check_github_access()
                # Only GitHub refusing the token fails it; offline or rate-limited says nothing about it.
                verdict = ("valid" if checked.connected and checked.source == "github_sign_in"
                           else "expired" if checked.state == github_account.GITHUB_STATE_INVALID_TOKEN else "error")
                account_tokens.record_check(account, verdict)
                statuses = [verdict]
            else:
                from row_bot.tools.x_tool import XTool
                statuses = [XTool().check_token_health()[0]]
            if all(status in {"valid", "refreshed"} for status in statuses):
                phase, message = "completed", "Account token is healthy."
            elif any(status in {"expired", "missing"} for status in statuses):
                phase, message = "failed", "Account token needs authentication. Reconnect this account."
            else:
                phase, message = "failed", "The account token could not be checked. Try again later."
        job["receipt"] = _receipt(command_id, account, action, phase, message, device=device)
        return job["receipt"]
    except (microsoft_account.SignInError, github_sign_in.SignInError) as error:
        with _LOCK:
            _JOBS.pop(key, None)
            _ACTIVE.discard(account)
        logger.info("%s gave no sign-in code (%s)", _NAMES[account], error.code)
        raise ClientPlatformError("account_device_code_unavailable") from None
    except Exception:
        with _LOCK:
            _JOBS.pop(key, None)
            _ACTIVE.discard(account)
        raise
    finally:
        if action != "start":
            with _LOCK:
                _ACTIVE.discard(account)


def accept_callback(*, account: str, state: str, code: str = "", error: str = "") -> str:
    """Finish a sign-in through Row-Bot's public address: the provider sent a browser back here, with no session.

    Only the one-time state of a waiting sign-in is accepted, once, before it
    expires and while the session that started it is still signed in. Returns
    the sign-in's outcome (``completed``, ``failed`` or ``cancelled``).
    """
    if account not in _NAMES or not 20 <= len(state) <= 512 or len(code) > 4096 or len(error) > 256:
        raise ClientPlatformError("account_callback_invalid")
    with _LOCK:
        _expire()
        job = next((job for job in _JOBS.values() if job.get("link") and job["account"] == account
                    and hmac.compare_digest(job["link"]["state"].encode(), state.encode())), None)
        # A sign-in finished by a pasted address never takes the callback route's answer.
        if job is None or job["link"]["used"] or job["link"].get("paste") or job["receipt"]["phase"] != "running":
            raise ClientPlatformError("account_callback_invalid")
        job["link"]["used"] = True  # One callback per state, whatever it brings.
    return _finish_link(job, account, code, error)


def accept_pasted_address(*, owner_id: str, command_id: str, account: str, address: str,
                          validate: Callable[[], None] = lambda: None) -> dict[str, Any]:
    """Finish a Google sign-in whose browser was on another device: the person pasted the address it ended on
    (EC-G3). Only this owner's own sign-in ``command_id``, one that asked for a pasted address, takes it, checked
    as an app's pasted sign-in is (``client_mcp_auth.pasted_answer``): exactly this sign-in's loopback address, its
    one-time state (its PKCE verifier never leaves Row-Bot), once, before it expires. Each refusal says which."""
    from row_bot.application.client_mcp_auth import pasted_answer
    from row_bot.mcp_client.auth import McpAuthError

    validate()
    with _LOCK:
        _expire()
        job = _JOBS.get(f"{owner_id}:{command_id}")
        link = (job or {}).get("link") or {}
        if job is None or job["account"] != account or not link.get("paste"):
            raise ClientPlatformError("mcp_auth_address_expired")  # Ended, or Row-Bot restarted since it began.
    try:
        answer = pasted_answer(address, link["redirect_uri"])
    except McpAuthError as error:
        raise ClientPlatformError(error.code) from None
    with _LOCK:
        same = hmac.compare_digest(link["state"].encode(), answer["state"].encode())
        if job["receipt"]["phase"] == "cancelled":
            raise ClientPlatformError("mcp_auth_address_expired")
        if link["used"]:
            raise ClientPlatformError("mcp_auth_address_used" if same else "mcp_auth_address_other")
        if not same:
            raise ClientPlatformError("mcp_auth_address_other")
        if job["receipt"]["phase"] != "running":
            raise ClientPlatformError("mcp_auth_address_expired")
        link["used"] = True
    _finish_link(job, account, answer["code"], answer["error"])
    return read_account_auth_receipt(owner_id=owner_id, command_id=command_id)


def _finish_link(job: dict[str, Any], account: str, code: str, error: str) -> str:
    """Exchange a sign-in's code from another device's browser and keep it; returns its outcome."""
    link = job["link"]
    name = _NAMES[account]
    phase, message = "failed", f"Signing in to {name} didn't finish. Existing tokens were kept. Retry from this account."
    try:
        job["validate"]()  # The session that started it is still signed in.
        if error or not code:
            message = f"{name} didn't allow the sign-in. Existing tokens were kept."
            raise PermissionError(error or "no code")
        with _token_client() as http:
            token = _google_tokens(link, code, http) if account == "google" else _x_tokens(link, code, http)
        with _LOCK:
            if job["cancelled"]:
                raise InterruptedError
            if _client(account, paste=link.get("paste", False)) != link["client"]:
                raise ValueError("the client changed during the sign-in")
            job["validate"]()
            message = _save_sign_in(account, token, add=job.get("add_account", False), pin=job.get("pin"))
        phase = "completed"
    except Exception as exc:
        if isinstance(exc, SignInRefused):
            message = str(exc)
        logger.info("A %s sign-in through Row-Bot's public address did not finish (%s)", name, type(exc).__name__)
    with _LOCK:
        if job["cancelled"] and phase != "completed":
            phase, message = "cancelled", "Sign-in stopped."
        # Its verifier and client are no longer needed.
        job["link"] = {"state": link["state"], "used": True, "paste": link.get("paste", False),
                       "redirect_uri": link["redirect_uri"]}
        try:
            job["receipt"] = _receipt(job["command_id"], account, "start", phase, message, device=job["device"])
        finally:
            _ACTIVE.discard(account)
    return phase


def read_account_auth_receipt(*, owner_id: str, command_id: str) -> dict[str, Any]:
    with _LOCK:
        _expire()
        job = _JOBS.get(f"{owner_id}:{command_id}")
        if job and job["receipt"]:
            if job.get("device_code") and job["receipt"].get("device_code"):
                return {**job["receipt"], "expires_in": max(0, int(job["device_code"]["deadline"] - time.monotonic()))}
            return job["receipt"]
    raise ClientPlatformError("account_receipt_missing")


def cancel_account_auth(*, owner_id: str, command_id: str) -> dict[str, Any]:
    with _LOCK:
        _expire()
        job = _JOBS.get(f"{owner_id}:{command_id}")
        if not job or job["action"] != "start" or not job["receipt"]:
            raise ClientPlatformError("account_receipt_missing")
        if job["receipt"]["phase"] == "running":
            job["cancelled"] = True
            job["stop"].set()  # A wait for the browser or for a code's answer ends now.
            link = job.get("link")
            if job.get("device_code"):
                # Nothing more is asked of Microsoft; a code allowed meanwhile is never saved.
                job["receipt"] = _receipt(command_id, job["account"], "start", "cancelled", "Sign-in stopped.",
                                          device=job["device"])
                _ACTIVE.discard(job["account"])
            elif link and not link["used"]:
                # Nothing runs until the callback, which can no longer use the state.
                link["used"] = True
                job["receipt"] = _receipt(command_id, job["account"], "start", "cancelled", "Sign-in stopped.",
                                          device=job["device"])
                _ACTIVE.discard(job["account"])
            else:
                job["receipt"] = _receipt(command_id, job["account"], "start", "cancel_requested", "Sign-in cancellation requested; the callback window may remain until it times out.",
                                          device=job["device"])
        return job["receipt"]
