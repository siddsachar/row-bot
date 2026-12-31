"""An app's saved settings as a backup holds them: without what signs in.

Header and variable values are always blanked. A link and a start command stay readable, so the app can still be
recognised after a restore; only the part that works like a password is replaced (``PLACEHOLDER``). What a pasted
setup brought besides is checked the same way.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from row_bot.integrations.inputs import secret_segment, secretish

PLACEHOLDER = "your-key"
_VALUES = ("headers", "env")
# Written by Row-Bot itself: identities, digests and which tools were accepted, never something typed.
_OWN = frozenset({"name", "auth", "source", "bundle", "tools", "inputs", "requirements", "managed_launch",
                  "plugin_prepared", "sign_in_scopes"})
_FILLED_IN = re.compile(r"\$?\{[^{}]*\}")  # A template's name for a value kept elsewhere.
_NAMED = re.compile(r"([A-Za-z][A-Za-z0-9_-]*)(\s*[:=]\s*)(\S.*)", re.DOTALL)
_SIGNS_IN = re.compile(r"((proxy-)?authorization|cookie|auth|pwd|pass|passphrase|sig)", re.IGNORECASE)
_AFTER_BEARER = re.compile(r"(bearer|basic)(\s+)(\S+)", re.IGNORECASE)
_FILE = re.compile(r".*[\\/][^\\/]*\.[A-Za-z0-9]{2,5}", re.DOTALL)  # Where a file with a key is, not the key.
_BASE64 = re.compile(r"[A-Za-z0-9+/_-]{20,}={1,2}")
# A package's or a workspace's name: words, each with a number at most. A known kind of key never counts as one.
_WORDS = re.compile(r"(?!(?:sk|pk|gh[a-z]|github|xox[a-z])[_-])(?:(?:[A-Z]?[a-z]+|[A-Z]+)\d{0,4}|\d+)"
                    r"(?:[_-](?:(?:[A-Z]?[a-z]+|[A-Z]+)\d{0,4}|\d+)){2,}")
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://")


def without_keys(server: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """A copy of one app's settings without its keys, and whether anything had to go."""
    kept: dict[str, Any] = {}
    for key, value in server.items():
        if key in _VALUES and isinstance(value, dict):
            kept[key] = {name: "" for name in value}
        else:
            kept[key] = value if key in _OWN else _clean(value, key)
    return kept, any(kept[key] != value and (key not in _VALUES or any(value.values())) for key, value in server.items())


def _clean(value: Any, name: str = "") -> Any:
    if isinstance(value, dict):
        return {key: {item: "" for item in inner} if key in _VALUES and isinstance(inner, dict) else _clean(inner, str(key))
                for key, inner in value.items()}
    if isinstance(value, list):
        return _arguments(value)
    if not isinstance(value, str) or not value:
        return value
    if _names_a_key(name) and not _template(value) and not _FILE.fullmatch(value):
        return PLACEHOLDER
    return _text(value)


def _arguments(values: list[Any]) -> list[Any]:
    """A start command's arguments: one that follows a flag named like a key is the key."""
    cleaned, flag = [], ""
    for value in values:
        another = isinstance(value, str) and value.startswith("--")
        cleaned.append(_clean(value, "" if another else flag))
        flag = value.lstrip("-") if isinstance(value, str) and value.startswith("-") and "=" not in value else ""
    return cleaned


def _names_a_key(name: str) -> bool:
    return secretish(name) or _SIGNS_IN.fullmatch(name) is not None


def _is_a_key(value: str) -> bool:
    return _BASE64.fullmatch(value) is not None or any(
        secret_segment(part) and _WORDS.fullmatch(part) is None for part in value.split("."))


def _text(value: str) -> str:
    if _SCHEME.match(value):
        return _address(value)
    if _BASE64.fullmatch(value):
        return PLACEHOLDER
    if signed := _AFTER_BEARER.fullmatch(value):
        return value if _template(value) else signed[1] + signed[2] + PLACEHOLDER
    if named := _NAMED.fullmatch(value.lstrip("-")):
        name, between, rest = named.groups()
        start = value[:len(value) - len(value.lstrip("-"))] + name + between
        return start + _clean(rest, name)
    if re.search(r"\s", value):  # A whole command in one line.
        parts = re.split(r"(\s+)", value)
        parts[::2] = _arguments(parts[::2])
        return "".join(parts)
    return PLACEHOLDER if _is_a_key(value) else value


def _address(value: str) -> str:
    """A link or a database's address: no password, no key in its path, its query or its end."""
    try:
        parts = urlsplit(value)
    except ValueError:
        return PLACEHOLDER
    account, at, place = parts.netloc.rpartition("@")
    if at and not _template(account):
        account = account.partition(":")[0] + ":" + PLACEHOLDER if ":" in account else PLACEHOLDER
    path = "/".join(PLACEHOLDER if _is_a_key(segment) else segment for segment in parts.path.split("/"))
    query = "&".join(_pair(pair) for pair in parts.query.split("&"))
    return urlunsplit((parts.scheme, account + at + place, path, query, _pair(parts.fragment)))


def _pair(pair: str) -> str:
    name, given, value = pair.partition("=")
    if not given:
        return PLACEHOLDER if _is_a_key(name) else pair
    return name + given + (PLACEHOLDER if value and not _template(value) and (_names_a_key(name) or _is_a_key(value))
                           else value)


def _template(value: str) -> bool:
    """Whether what is left of *value* besides its templates is no more than a scheme's name (``Bearer {key}``)."""
    return bool(_FILLED_IN.search(value)) and re.fullmatch(r"(bearer|basic|token)?[\s:]*",
                                                           _FILLED_IN.sub("", value), re.IGNORECASE) is not None
