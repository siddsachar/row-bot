"""Several Google accounts (EC-G4): a default one, and others a chat names by their address.

The default account's sign-in stays in the keychain slot ``google``, exactly as before several accounts: with one
account nothing changes, and an older Row-Bot (5.5) still finds a working sign-in. Each other account keeps its
sign-in in its own slot, ``google:<subject>`` (Google's lasting ID for the account, from the sign-in's id_token).
What isn't secret, each other account's subject and address in the order they were added, is listed in
``google/accounts.json`` in the data folder. Tokens never leave the keychain.

A call that names no account uses the default one, for reads and changes alike. A read may also name ``all``: it
runs for every account, each result labelled with its address. A change never takes ``all``.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import dataclass
from pathlib import Path

from row_bot import account_tokens, file_replace
from row_bot.data_paths import get_row_bot_data_dir

logger = logging.getLogger(__name__)

DEFAULT_SLOT = "google"
MAX_ACCOUNTS = 8
ALL = "all"
_LOCK = threading.RLock()


class GoogleAccountChoice(ValueError):
    """Which Google account a call means isn't clear; the message says so in plain words."""


@dataclass(frozen=True)
class GoogleAccount:
    subject: str  # "" for a default sign-in from before 5.6, which didn't ask Google who it is.
    address: str
    default: bool = False

    @property
    def slot(self) -> str:
        return DEFAULT_SLOT if self.default else f"google:{self.subject}"

    @property
    def label(self) -> str:
        return self.address or "Google account"


def _path() -> Path:
    return get_row_bot_data_dir() / "google" / "accounts.json"


def _others_listed() -> list[GoogleAccount]:
    try:
        raw = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    found: list[GoogleAccount] = []
    for item in raw.get("accounts") or [] if isinstance(raw, dict) else []:
        if not isinstance(item, dict):
            continue
        subject, address = str(item.get("subject") or ""), str(item.get("address") or "")[:256]
        if account_tokens.GOOGLE_ACCOUNT.fullmatch(f"google:{subject}") and all(a.subject != subject for a in found):
            found.append(GoogleAccount(subject, address))
    return found


def _write_others(accounts: list[GoogleAccount]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps({"schema_version": 1, "accounts": [
        {"subject": account.subject, "address": account.address} for account in accounts]}, indent=2)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(text, encoding="utf-8")
    file_replace.replace(temporary, path)


def default() -> GoogleAccount | None:
    """The default account, or None when Google isn't signed in."""
    info = account_tokens.read(DEFAULT_SLOT)
    if info is None:
        return None
    return GoogleAccount(str(info.get(account_tokens.GOOGLE_SUBJECT) or ""),
                         str(info.get(account_tokens.GOOGLE_ADDRESS) or "")[:256], default=True)


def listed() -> list[GoogleAccount]:
    """Every connected Google account: the default first, then the others in the order they were added. Another
    account whose sign-in the keychain no longer holds isn't listed."""
    with _LOCK:
        first = default()
        if first is None:
            return []
        others = [account for account in _others_listed()
                  if account.subject != first.subject and account_tokens.read(account.slot) is not None]
        return [first, *others]


def several() -> bool:
    """Whether more than one Google account is connected (only then does a chat name one)."""
    return len(listed()) > 1


def names(accounts: list[GoogleAccount]) -> str:
    """"a@x.com", "a@x.com or b@y.com", "a@x.com, b@y.com or c@z.com"."""
    labels = [account.label for account in accounts]
    return labels[0] if len(labels) == 1 else f"{', '.join(labels[:-1])} or {labels[-1]}"


def resolve(account: str | None, *, read: bool) -> list[GoogleAccount]:
    """The accounts a call means: the default when it names none; the one whose address it names; or, for a read
    only, every account (``all``). Raises GoogleAccountChoice in plain words."""
    accounts = listed()
    if not accounts:
        raise GoogleAccountChoice("Google isn't connected. The person can connect it in Settings › Apps › Google.")
    wanted = str(account or "").strip()
    if not wanted:
        return accounts[:1]
    if wanted.casefold() == ALL:
        if not read:
            raise GoogleAccountChoice("A change goes to one Google account; name it. Nothing was changed. "
                                      f"Connected: {names(accounts)}.")
        return accounts
    found = next((item for item in accounts if item.address.casefold() == wanted.casefold()), None)
    if found is None:
        raise GoogleAccountChoice(f"No connected Google account is {wanted}. Connected: {names(accounts)}.")
    return [found]


def save(token: dict, *, add: bool) -> GoogleAccount:
    """Keep a new Google sign-in. One for an account already connected replaces that account's; one for another
    account is added when the person asked to add an account (``add``) and otherwise replaces the default's, as
    signing in again always did. The first account is the default. Raises AccountTokenError when the keychain
    can't keep it, or GoogleAccountChoice when no more accounts fit."""
    subject = str(token.get(account_tokens.GOOGLE_SUBJECT) or "")
    address = str(token.get(account_tokens.GOOGLE_ADDRESS) or "")[:256]
    with _LOCK:
        first = default()
        others = _others_listed()
        known = next((item for item in others if subject and item.subject == subject), None)
        if known is not None:
            account_tokens.write(known.slot, token)
            _write_others([GoogleAccount(subject, address) if item == known else item for item in others])
            return GoogleAccount(subject, address)
        # The default's own account: by its subject, or (an older sign-in that didn't say it) by its address.
        same = first is not None and (first.subject == subject if first.subject else first.address == address)
        if first is None or same or not add or not subject:
            # The default's own sign-in again, the first account, or (not adding) signing in again as before.
            account_tokens.write(DEFAULT_SLOT, token)
            return GoogleAccount(subject, address, default=True)
        if len(others) + 1 >= MAX_ACCOUNTS:
            raise GoogleAccountChoice(f"Row-Bot keeps up to {MAX_ACCOUNTS} Google accounts. Disconnect one first.")
        added = GoogleAccount(subject, address)
        account_tokens.write(added.slot, token)
        _write_others([*others, added])
        return added


def make_default(subject: str) -> GoogleAccount:
    """Make another account the default: its sign-in moves to ``google`` and the old default's to its own slot.
    The old default's is saved first, so a failure part-way loses no sign-in."""
    with _LOCK:
        first = default()
        others = _others_listed()
        chosen = next((item for item in others if item.subject == subject), None)
        if first is None or chosen is None:
            raise GoogleAccountChoice("That Google account isn't connected any more.")
        if not first.subject:
            raise GoogleAccountChoice(f"Sign in to {first.label} again first, so Row-Bot knows which account it is.")
        old, new = account_tokens.read(DEFAULT_SLOT), account_tokens.read(chosen.slot)
        if old is None or new is None:
            raise GoogleAccountChoice("That Google account isn't connected any more.")
        moved = GoogleAccount(first.subject, first.address)
        account_tokens.write(moved.slot, old)
        _write_others([moved if item == chosen else item for item in others])
        account_tokens.write(DEFAULT_SLOT, new)
        account_tokens.delete(chosen.slot)
        return GoogleAccount(chosen.subject, chosen.address, default=True)


def remove(subject: str | None) -> GoogleAccount | None:
    """Disconnect one account (the default's when ``subject`` is None or names it). Removing the default makes the
    next account the default. Returns the account removed, or None when it wasn't connected."""
    with _LOCK:
        first = default()
        others = _others_listed()
        if first is not None and (subject is None or subject == first.subject):
            for index, successor in enumerate(others):
                token = account_tokens.read(successor.slot)
                if token is not None:
                    account_tokens.write(DEFAULT_SLOT, token)
                    account_tokens.delete(successor.slot)
                    _write_others(others[index + 1:])
                    return first
            account_tokens.delete(DEFAULT_SLOT)
            _write_others([])
            return first
        gone = next((item for item in others if item.subject == subject), None)
        if gone is None:
            return None
        account_tokens.delete(gone.slot)
        _write_others([item for item in others if item != gone])
        return gone


UNKNOWN_SUBJECT = "?"  # A default sign-in from before 5.6, whose account Google wasn't asked to name.


def subject_of(slot: str) -> str:
    """Google's lasting ID for the account behind *slot* (its memories are tagged with it), or :data:`UNKNOWN_SUBJECT`
    for a default sign-in that never said."""
    if slot != DEFAULT_SLOT:
        return slot.split(":", 1)[1]
    first = default()
    return first.subject if first is not None and first.subject else UNKNOWN_SUBJECT


def changed() -> None:
    """The accounts changed: chats built since rebuild their Google tools, which name the accounts while there are
    several and nothing more with one."""
    from row_bot.tools import registry

    registry._invalidate_agent_cache()
