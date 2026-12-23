"""Google, X and Microsoft sign-ins, kept only in the system keychain.

Each account's saved sign-in is one keychain entry (namespace ``accounts``): ``google`` (Google's
authorised-user token, shared by Gmail and Calendar), ``google_client`` (the person's own Desktop
client), one per X account, ``x:<its numeric user ID>`` (``x_accounts``; before 5.3 the one X
sign-in was ``x``, which becomes the first of them), and ``microsoft`` and ``microsoft_client`` (Outlook's,
in ``microsoft_account``). Earlier versions kept them as files in the data folder. ``migrate`` copies each
into the keychain, reads it back and compares, and only then deletes the files holding that grant;
until that copy is verified (the keychain unavailable, say) the old file is still read, so a sign-in
keeps working, but nothing writes a token file again. Gmail's and Calendar's files may hold two
different grants (each signed in on its own before 3.12): Gmail's moves, Calendar's file stays, and
Google reads as needing a new sign-in, which replaces both.

The last real check of a sign-in (an explicit Check, Monitor, the start-up and six-hourly checks, or a
sign-in that just saved it) is remembered with a digest of what it checked. While the saved sign-in is
unchanged the account reads as connected or as needing a reconnect; once anything replaces it, it reads
as saved and not checked again. Reading a state never refreshes a token or contacts a provider.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from row_bot import secret_store
from row_bot.data_paths import get_row_bot_data_dir

logger = logging.getLogger(__name__)

NAMESPACE = "accounts"
# Account sign-in -> the files earlier versions kept it in (inside the data folder).
LEGACY = {"google": ("gmail/token.json", "calendar/token.json"), "google_client": ("gmail/credentials.json",),
          "x": ("x/token.json",), "microsoft": (), "microsoft_client": (),  # Microsoft's were never files.
          "github": ()}  # Sign in with GitHub (GH1): never a file either.
MAX_BYTES = 64 * 1024
# One X account's sign-in: ``x:`` and its numeric user ID.
X_ACCOUNT = re.compile(r"^x:[0-9]{1,20}$")
# Another Google account's sign-in (EC-G4): ``google:`` and its Google subject. The default account's stays in
# ``google``, as before several accounts, so one account (and an older Row-Bot) reads it as it always did.
GOOGLE_ACCOUNT = re.compile(r"^google:[0-9A-Za-z_-]{1,128}$")
# What Row-Bot's one Google sign-in asks for when the person chose no other products: Gmail's and Calendar's
# scopes. The products and their scopes are ``google_mcp.PRODUCTS``; Google lets the person untick any of them.
GOOGLE_SCOPES = ("https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.compose",
                 "https://www.googleapis.com/auth/calendar.events",
                 "https://www.googleapis.com/auth/calendar.calendarlist.readonly")
# When Google said a sign-in's refresh token ends (its ``refresh_token_expires_in``, given for a client in Testing),
# kept beside the grant; absent when Google said nothing.
GOOGLE_ENDS = "row_bot_refresh_ends_at"
# Who signed in ("you@gmail.com", from Google's id_token), kept beside the grant; absent for a sign-in from
# before 5.6, which didn't ask Google for it.
GOOGLE_ADDRESS = "row_bot_address"
# Which Google account signed in (the id_token's ``sub``, Google's own lasting ID for it), kept beside the grant;
# absent for a sign-in from before 5.6.
GOOGLE_SUBJECT = "row_bot_subject"
# What every Google sign-in asks for besides its products: who signed in, for Settings to name the account.
GOOGLE_IDENTITY = ("openid", "email")
_LOCK = threading.RLock()
_GOOGLE_REFRESH: dict[str, threading.Lock] = {}  # Slot -> one refresh at a time; others use the token it saved.
_CHECKS: dict[str, tuple[str, bool]] = {}  # Account -> (digest of the sign-in checked, whether it passed).
RETRY_SECONDS = 300
_RETRY_AT: dict[str, float] = {}  # Account -> when a read may try the keychain copy again after it failed.


class AccountTokenError(RuntimeError):
    """The keychain could not keep an account's sign-in; nothing was written to a file instead."""


def _known(name: str) -> bool:
    return name in LEGACY or bool(X_ACCOUNT.fullmatch(name)) or bool(GOOGLE_ACCOUNT.fullmatch(name))


def is_google(name: str) -> bool:
    """Whether a slot holds a Google account's sign-in (the default's ``google``, or another's)."""
    return name == "google" or bool(GOOGLE_ACCOUNT.fullmatch(name))


def _legacy(name: str) -> list[Path]:
    root = get_row_bot_data_dir(create=False)
    return [root / relative for relative in LEGACY.get(name, ()) if (root / relative).is_file()]


def _parse(text: str | None) -> dict | None:
    if not text or len(text.encode("utf-8")) > MAX_BYTES:
        return None
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) and value else None


def _stored(name: str) -> str | None:
    try:
        return secret_store.get_secret(name, namespace=NAMESPACE)
    except secret_store.SecretStoreError:
        return None


def _file_text(path: Path) -> str | None:
    try:
        if path.stat().st_size > MAX_BYTES:
            return None
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None


def _moment(value: object) -> datetime | None:
    """An ``expiry`` (Google: ISO, UTC) or ``expires_at`` (X: Unix time) as a time; None if unreadable."""
    if isinstance(value, bool):
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, timezone.utc)
        if isinstance(value, str):
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None
    return None


def _scopes(value: dict) -> list[str]:
    """The scopes a saved Google sign-in lists (none listed: [])."""
    listed = value.get("scopes")
    listed = listed.split() if isinstance(listed, str) else listed
    return [scope for scope in listed if isinstance(scope, str)] if isinstance(listed, list) else []


def _covers(value: dict, scopes: Iterable[str]) -> bool:
    """Whether a sign-in serves these scopes; one that lists none is taken at its word."""
    listed = _scopes(value)
    return not listed or set(scopes) <= set(listed)


def _same(one: str | None, other: str | None) -> bool:
    """Whether two saved sign-ins are one grant: the same, or one client's refresh token in copies each
    refreshed on its own (5.0.0's Gmail and Calendar files)."""
    first, second = _parse(one), _parse(other)
    if first is None or second is None:
        return False
    return first == second or (bool(first.get("refresh_token")) and all(
        first.get(key) == second.get(key) for key in ("client_id", "refresh_token")))


def _newest(texts: list[str]) -> str:
    """Of several copies of one grant, the one whose access lasts longest, listing every scope the copies list.
    5.0.0's Gmail and Calendar each refreshed their own copy for their own scope only; that copy's access token
    then serves only its scope, so it is left out and the first use refreshes it for all of them."""
    floor = datetime.min.replace(tzinfo=timezone.utc)

    def lasts(text: str) -> datetime:
        value = _parse(text) or {}
        return _moment(value.get("expiry", value.get("expires_at"))) or floor
    chosen = max(texts, key=lasts)
    value = _parse(chosen) or {}
    listed = list(dict.fromkeys(scope for text in texts for scope in _scopes(_parse(text) or {})))
    if _covers(value, listed):
        return chosen
    value = {key: item for key, item in value.items() if key not in {"token", "expiry"}}
    return json.dumps({**value, "scopes": listed}, separators=(",", ":"))


def _remove_files(name: str, like: str | None = None) -> int:
    """Delete the old sign-in files; given ``like``, only those holding that same grant. Returns how many hold
    another grant and were left in place."""
    other = 0
    for path in _legacy(name):
        if like is not None and not _same(like, _file_text(path)):
            other += 1
            continue
        try:
            path.unlink()
        except OSError:
            logger.warning("An old %s sign-in file could not be removed; it is retried on the next start", name)
    return other


def _migrate(name: str) -> bool:
    """Copy an old file's sign-in into the keychain; delete a file only once the keychain holds its grant (the
    copy read back the same), and never one holding another grant."""
    files = _legacy(name)
    if not files:
        return False
    texts = [text for text in (_file_text(path) for path in files) if _parse(text)]
    if not texts:
        logger.warning("An old %s sign-in file could not be read; it was left in place", name)
        return False
    current = _stored(name)
    if _parse(current) is not None:
        chosen = current  # The keychain's copy is this version's own: a file of its grant is what earlier ones left.
    else:
        # The copies of the first file's grant. Gmail and Calendar could hold two different grants (each signed in on
        # its own before 3.12); the other is never merged in, and its file stays.
        chosen = _newest([text for text in texts if _same(texts[0], text)])
    try:
        if chosen != current:
            secret_store.set_secret(name, chosen, namespace=NAMESPACE)
        if _stored(name) != chosen:
            raise secret_store.SecretStoreError("verification failed")
    except secret_store.SecretStoreError:
        logger.warning("The %s sign-in stays in its old file until the system keychain can keep it", name)
        _RETRY_AT[name] = time.monotonic() + RETRY_SECONDS
        return False
    _RETRY_AT.pop(name, None)
    if _remove_files(name, chosen):
        logger.warning("An old %s sign-in file holds a different sign-in from the saved one; it was left in place "
                       "and is not used. Signing in again replaces it", name)
    return chosen != current


def migrate() -> dict[str, int]:
    """Move every sign-in still kept in a file into the keychain (start-up, and the first read of each)."""
    with _LOCK:
        moved = sum(_migrate(name) for name in LEGACY)
        return {"migrated": moved, "kept": sum(1 for name in LEGACY if _legacy(name))}


def _text(name: str) -> str | None:
    """The saved sign-in's text: the keychain's, or (not copied yet) the old file's."""
    text = _stored(name)
    if _parse(text) is None and _legacy(name):
        if time.monotonic() >= _RETRY_AT.get(name, 0.0):  # A failed copy is tried again after a while, not per read.
            _migrate(name)
        text = _stored(name)
        if _parse(text) is None:  # The keychain can't keep it yet: the old file still works, read-only.
            text = next((found for found in (_file_text(path) for path in _legacy(name)) if _parse(found)), None)
    return text if _parse(text) is not None else None


def read(name: str) -> dict | None:
    """One account's saved sign-in (``google``, ``google_client``, ``x``, ``x:<user ID>``, ``microsoft`` or
    ``microsoft_client``), or None."""
    with _LOCK:
        return _parse(_text(name))


def write(name: str, value: dict[str, Any]) -> None:
    """Save a sign-in in the keychain only, checked by reading it back; an old file beside it is removed."""
    text = json.dumps(value, separators=(",", ":"))
    if not _known(name) or not isinstance(value, dict) or len(text.encode("utf-8")) > MAX_BYTES:
        raise AccountTokenError("invalid_account_token")
    with _LOCK:
        previous = _text(name)
        try:
            secret_store.set_secret(name, text, namespace=NAMESPACE)
            if _stored(name) != text:
                raise secret_store.SecretStoreError("verification failed")
        except secret_store.SecretStoreError:
            raise AccountTokenError("secure_storage_unavailable") from None
        # A refresh (the same grant) clears only that grant's old files; a new sign-in replaces them all.
        _remove_files(name, text if _same(previous, text) else None)


def delete(name: str) -> None:
    """Forget a sign-in: its keychain entry and any old file."""
    with _LOCK:
        _remove_files(name)
        try:
            secret_store.delete_secret(name, namespace=NAMESPACE)
        except secret_store.SecretStoreError:
            raise AccountTokenError("secure_storage_unavailable") from None
        _CHECKS.pop(name, None)


def digest(name: str) -> str:
    """Identifies the saved sign-in without revealing it ("" when there is none)."""
    with _LOCK:
        text = _text(name)
    return hashlib.sha256(text.encode("utf-8")).hexdigest() if text else ""


def record_check(name: str, status: str) -> None:
    """Remember a check's verdict for the sign-in as the check left it. ``valid`` and ``refreshed`` pass and
    ``expired`` fails; any other status (an error, nothing saved) says nothing. Documentation captures never
    probe, so their suppressed answers are not remembered."""
    from row_bot.docs_capture import is_docs_capture
    if status not in {"valid", "refreshed", "expired"} or is_docs_capture():
        return
    current = digest(name)
    with _LOCK:
        if current:
            _CHECKS[name] = (current, status != "expired")
        else:
            _CHECKS.pop(name, None)


def saved_sign_ins() -> list[str]:
    """The apps signed in on this computer, by name (Gmail, Google Calendar, X, Outlook), read from the
    keychain as they are: nothing is copied, refreshed or checked. A backup lists them to sign in again,
    as their sign-ins stay here."""
    from row_bot import x_accounts

    with _LOCK:
        google = _parse(_stored("google")) or {}
        x = any(_parse(_stored(name)) for name in ("x", *(f"x:{account.id}" for account in x_accounts.listed())))
        outlook = _parse(_stored("microsoft")) is not None
    from row_bot import google_mcp

    names = [google_mcp.PRODUCTS[key].name for key in _granted(google)] if google else []
    return names + (["X"] if x else []) + (["Outlook"] if outlook else [])


def _granted(value: dict) -> list[str]:
    """The Google products a saved sign-in allows; one that lists no scopes is one of 5.0's, for Gmail and
    Calendar."""
    from row_bot import google_mcp

    listed = _scopes(value)
    return google_mcp.granted_products(listed) if listed else list(google_mcp.DEFAULT_PRODUCTS)


def google_granted(slot: str = "google") -> set[str]:
    """The Google products (their tool groups: ``gmail``, ``calendar``, ``google_drive``…) a saved Google sign-in
    allows (the default account's unless ``slot`` names another); empty when there is none."""
    info = read(slot)
    return set(_granted(info)) if info is not None else set()


def google_address(slot: str = "google") -> str:
    """Who a saved Google sign-in is ("you@gmail.com"), or "" when there is none or it didn't say."""
    return str((read(slot) or {}).get(GOOGLE_ADDRESS) or "")


def _id_token_claims(id_token: object) -> dict:
    import base64

    try:
        part = str(id_token).split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError, TypeError):
        return {}
    return claims if isinstance(claims, dict) else {}


def id_token_email(id_token: object) -> str:
    """The verified email in an id_token Google's token endpoint just returned over TLS (shown, never trusted
    for access), or ""."""
    claims = _id_token_claims(id_token)
    email = claims.get("email") if claims.get("email_verified") is True else None
    return email[:256] if isinstance(email, str) and "@" in email else ""


def id_token_subject(id_token: object) -> str:
    """Which Google account an id_token from Google's token endpoint is (its ``sub``), or "" when it doesn't say."""
    subject = _id_token_claims(id_token).get("sub")
    return subject if isinstance(subject, str) and GOOGLE_ACCOUNT.fullmatch(f"google:{subject}") else ""


def google_sign_in_ends_at(slot: str = "google") -> str | None:
    """When Google said a saved sign-in ends (ISO, UTC), or None when it said nothing."""
    info = read(slot) or {}
    moment = _moment(info.get(GOOGLE_ENDS))
    return moment.isoformat().replace("+00:00", "Z") if moment else None


def state(name: str) -> str:
    """One sign-in's state from its last check or its own expiry: ``connected`` or ``invalid`` while it is as
    its last check left it; otherwise ``not_authenticated`` (none saved), ``expired`` (the access ran out
    and there is no refresh token, or Google's end for the sign-in has passed) or ``saved_unchecked``. A Google
    sign-in with no Google product's access is ``invalid``: it needs signing in again."""
    with _LOCK:
        text = _text(name)
        checked = _CHECKS.get(name)
    if text is None:
        return "not_authenticated"
    value = _parse(text) or {}
    if is_google(name) and not _granted(value):
        return "invalid"  # No Google product's access: it needs signing in again.
    ends = _moment(value.get(GOOGLE_ENDS)) if is_google(name) else None
    if ends is not None and ends <= datetime.now(timezone.utc):
        return "expired"  # Google said when it ends this sign-in (a client in Testing), and that has passed.
    if checked is not None and checked[0] == hashlib.sha256(text.encode("utf-8")).hexdigest():
        return "connected" if checked[1] else "invalid"
    expiry = value.get("expiry", value.get("expires_at"))
    if expiry is None:
        return "saved_unchecked"
    moment = _moment(expiry)
    if moment is None:
        return "unavailable"
    return "expired" if moment <= datetime.now(timezone.utc) and not value.get("refresh_token") else "saved_unchecked"


def lapsed(name: str) -> bool:
    """Whether the saved sign-in is known not to work: its last check failed, or its access ran out with
    nothing to renew it. Signing in again clears it, as the check belongs to the sign-in it checked."""
    with _LOCK:
        text = _text(name)
        checked = _CHECKS.get(name)
    if text is None:
        return False
    if checked is not None and checked[0] == hashlib.sha256(text.encode("utf-8")).hexdigest():
        return not checked[1]
    return state(name) == "expired"


def google_client(own_file: str | None = None) -> dict | None:
    """The person's own Google Desktop client: from the keychain, or a client file they keep themselves
    outside Row-Bot's data folder (theirs, so it is read where it is and never moved). ``own_file`` is that
    file's path as Gmail's settings name it (read from them when not given)."""
    found = read("google_client")
    if found is not None:
        return found
    root = get_row_bot_data_dir(create=False)
    configured = own_file
    if configured is None:
        from row_bot import tool_configuration
        try:
            with tool_configuration.transaction():  # Never in the middle of a save (B408).
                raw = json.loads((root / "tools_config.json").read_text(encoding="utf-8"))
            configured = raw.get("tool_configs", {}).get("gmail", {}).get("credentials_path")
        except (OSError, ValueError, AttributeError, TypeError):
            return None
    if not isinstance(configured, str) or not configured:
        return None
    path = Path(configured).expanduser()
    try:
        inside = path.resolve().is_relative_to(root.resolve())
    except (OSError, ValueError):
        return None
    if not path.is_absolute() or inside:
        return None
    return _parse(_file_text(path))


def google_credentials(slot: str = "google") -> Any:
    """A saved Google sign-in (the default account's unless ``slot`` names another) as credentials for Google's
    servers, refreshed (once, whoever asks) when its access has run out; the refreshed token goes back to the
    keychain only."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    info = read(slot)
    if info is None:
        raise AccountTokenError("not_signed_in")
    # The token's own scopes (every product together): a refresh never narrows what another one needs.
    credentials = Credentials.from_authorized_user_info(info)
    if credentials.valid:
        return credentials
    with _LOCK:
        lock = _GOOGLE_REFRESH.setdefault(slot, threading.Lock())
    with lock:
        info = read(slot)  # Another request may have refreshed it while this one waited.
        if info is None:
            raise AccountTokenError("not_signed_in")
        credentials = Credentials.from_authorized_user_info(info)
        if credentials.valid:
            return credentials
        if not credentials.refresh_token:
            raise RuntimeError("The Google sign-in has run out and has no refresh token")
        credentials.refresh(Request())
        if not credentials.valid:
            raise RuntimeError("Refreshing the Google sign-in did not produce valid credentials")
        refreshed = json.loads(credentials.to_json())
        for kept in (GOOGLE_ENDS, GOOGLE_ADDRESS, GOOGLE_SUBJECT):  # A refresh changes neither when it ends nor who.
            if kept in info:
                refreshed[kept] = info[kept]
        try:
            write(slot, refreshed)
        except AccountTokenError:
            logger.warning("The refreshed Google sign-in could not be saved; it is used for this request only")
        return credentials


def check_google(slot: str = "google") -> tuple[str, str]:
    """Probe a saved Google sign-in, refreshing it if its access has run out; the verdict is remembered."""
    result = _probe_google(slot)
    record_check(slot, result[0])
    return result


def _probe_google(slot: str) -> tuple[str, str]:
    info = read(slot)
    if info is None:
        return ("missing", "No saved Google sign-in")
    try:
        from google.oauth2.credentials import Credentials

        existing = Credentials.from_authorized_user_info(info)
        if existing.valid:
            return ("valid", "Token is valid")
        if not existing.refresh_token:
            return ("expired", "Token expired and no refresh token available")
        from row_bot.docs_capture import is_docs_real_data_capture
        if is_docs_real_data_capture():
            return ("expired", "Token refresh suppressed during authorized capture")
        google_credentials(slot)
        return ("refreshed", "Token refreshed successfully")
    except Exception as exc:
        error = str(exc).lower()
        if "invalid_grant" in error or "revoked" in error:
            return ("expired", "Refresh token expired or revoked — re-authenticate in Settings")
        return ("error", f"Token check failed: {type(exc).__name__}")
