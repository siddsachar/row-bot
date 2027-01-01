"""An app's saved settings as a backup holds them: without what signs in.

Header and variable values are blanked, unless they only name what the app itself asks for (``Bearer {api_key}``, where
a key typed again after a restore goes) or are its recipe's own, public text. A link and a start command stay readable,
so the app can still be recognised after a restore; only the part that works like a password is replaced
(``PLACEHOLDER``). What a pasted setup brought besides is checked the same way. A text that names a key and can't be taken apart safely (a quote left
open, JSON cut short) is replaced whole: a placeholder too many is better than a key. Around a placeholder the text
stays as it was, letter by letter.

Every step reads a text once from its start to its end, however long it is.
"""
from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Callable
from typing import Any, NoReturn
from urllib.parse import unquote
from uuid import uuid4

from row_bot.integrations.inputs import key_of, secret_segment, secretish
from row_bot.mcp_client.recipe_values import declared

PLACEHOLDER = "your-key"
_VALUES = ("headers", "env")
# Written by Row-Bot itself: identities, digests and which tools were accepted. Some hold a copy of what a person typed
# (a start command, a link), or what a pasted setup brought.
_OWN = frozenset({"name", "auth", "source", "bundle", "tools", "inputs", "requirements", "managed_launch",
                  "plugin_prepared", "sign_in_scopes"})
_TYPED = ("args", "command", "url", "default")
_NEVER_TYPED = ("name", "key", "auth", "auth_bindings", "catalog", "enabled")
# What a prepared package was prepared for (``auth.binding``).
_PREPARED_FOR = ("source", "transport", "url", "command", "args", "input_values")

_SIGNS_IN = re.compile(r"(proxy-)?authorization|cookie|(basic[_-]?)?auth|pwd?|pass|passphrase|sig|creds|jwt|bearer", re.IGNORECASE)
_COUNTED = re.compile(r"\d{1,9}[km]?", re.IGNORECASE)  # ``--max-tokens 4096``: how many, not which.
_CHOICES = frozenset({"true", "false", "none", "null", "oauth", "oauth2", "basic", "bearer"})
_USERS = frozenset({"u", "user", "userpwd", "proxy-user"})
_SMALL = re.compile(r"\d{1,7}")
_PLACES = re.compile(r"(.*[_-])?(org|organi[sz]ation|workspace|project|tenant|subscription|client(?=[_-]?id))s?([_-]?ids?)?",
                     re.IGNORECASE)
_COMMITS = re.compile(r"(.*[_-])?commits?([_-]?(id|sha|hash))?", re.IGNORECASE)
_COMMIT = re.compile(r"[0-9a-f]{40}", re.IGNORECASE)
_GUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)
_BOT = re.compile(r"bot\d+:.+", re.IGNORECASE)
_BASE64 = re.compile(r"[A-Za-z0-9+/_-]{20,}={1,2}")
_WITH_SIGNS = re.compile(r"[A-Za-z0-9+/]{20,}")
_WORD = re.compile(r"([A-Z]?[a-z]+|[A-Z]+)\d{0,4}|\d+")
_KNOWN_KIND = re.compile(r"(sk|pk|gh[a-z]|github|xox[a-z])[_-]", re.IGNORECASE)
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://")
_WAYS = ("", "bearer", "basic", "token", "apikey")
_WAY = re.compile(r"(bearer|basic|token|apikey)\s+", re.IGNORECASE)  # The word before the key in ``Authorization``.
# A name for a value kept elsewhere: ``{token}``, ``${NOTES_KEY}``, ``${input:notes}``, ``$NOTES_KEY``, ``%NOTES_KEY%``.
_ELSEWHERE = re.compile(r"\$?\{(?:(?:env|input):)?[A-Za-z_][A-Za-z0-9_.-]*\}|\$[A-Z][A-Z0-9_]*(?![A-Za-z0-9])|%[A-Z][A-Z0-9_]*%")
_DECLARED = re.compile(r"\{([A-Za-z_][A-Za-z0-9_.-]*)\}")
# Go's way to write a database's address: ``jo:password@tcp(db:3306)/shop``.
_GO_DATABASE = re.compile(r"([^\s:/@]+:)\S+(@(?:tcp|unix)\(.*)", re.DOTALL)
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*")
_LABEL = re.compile(r"(?:\$|--?|/)?(?:env:)?([A-Za-z_][A-Za-z0-9_.\[\]-]*)", re.IGNORECASE)
_BEFORE_JSON = re.compile(r"-{0,2}[A-Za-z_][A-Za-z0-9_.-]*[:=]\s*(?=[\[{])")
_FLAG = re.compile(r"--?([A-Za-z][A-Za-z0-9_.-]*)")
_FLAG_LIKE = re.compile(r"--?[A-Za-z][A-Za-z-]*(=.*)?", re.DOTALL)
_FILE_START = re.compile(r"[A-Za-z]:[\\/]|[\\/]|(~|\.\.?)[\\/]")
_FILE_END = re.compile(r"\.[A-Za-z0-9]{2,5}")
# The parts of a JSON text that aren't its signs: a name with its colon, or a value.
_JSON_PART = re.compile(r'"(?:[^"\\]|\\.)*"(\s*:)?|[^\s\[\]{},:"]+')
_KEY_FILES = (".pem", ".key", ".json", ".txt", ".p12", ".pfx", ".crt", ".env", ".yaml", ".yml", ".toml", ".ini")


class _Unclear(Exception):
    """A text whose parts can't be told apart."""


def without_keys(server: dict[str, Any], recipe: Callable[[], dict[str, Any]] = dict) -> tuple[dict[str, Any], bool]:
    """A copy of one app's settings without its keys, and whether it has to be signed in to again: something had to go,
    or its key is kept elsewhere. *recipe* finds the recipe it was set up from, for a value that recipe may have set."""
    kept: dict[str, Any] = {}
    auth, known = server.get("auth"), declared(server)
    for key, value in server.items():
        if key in _VALUES:
            kept[key] = _blanked(value, known)
        elif key in _OWN:
            odd = value is not None and not isinstance(value, {"name": str, "auth": dict}.get(key, (dict, list, bool)))
            kept[key] = "" if odd else value if key in _NEVER_TYPED else _copied(value)
        else:
            kept[key] = _clean(value, key)
    changed = [key for key, value in server.items() if kept[key] != value]
    public = recipe() if changed else {}
    for key in changed:  # What the recipe says letter by letter is public, whatever it looks like.
        value = server[key]
        if public.get(key) == value:
            kept[key] = value
        elif key in _VALUES and isinstance(value, dict):
            kept[key].update({name: text for name, text in value.items() if text and (public.get(key) or {}).get(name) == text})
    launch, args = server.get("managed_launch"), server.get("args") or []
    if (public and isinstance(launch, dict) and all(server.get(key) == public.get(key) for key in ("command", "args"))
            and all(text in args for text in launch.get("args") or [])):
        kept["managed_launch"] = launch
    touched = any(kept[key] != value and (key not in _VALUES or not isinstance(value, dict) or any(value.values()))
                  for key, value in server.items())
    if "managed_launch" in kept and any(kept.get(key) != server.get(key) for key in ("managed_launch", *_PREPARED_FOR)):
        del kept["managed_launch"]  # Prepared for another start command: the app then says it has to be prepared again.
    return kept, touched or isinstance(auth, dict) and bool(auth.get("credential_ref"))


def asked_again(name: str, server: dict[str, Any], before: dict[str, Any] | None = None) -> dict[str, Any]:
    """An app the person set up themselves, as it came out of ``without_keys``: no recipe names what it needs, so each
    value that had to go is a key to type again, as after any key's move to another computer. *before* says which were
    there; without it (an older backup) every empty one counts."""
    from row_bot.mcp_client.auth import McpAuthError, binding, validate_metadata
    from row_bot.mcp_client.config import normalize_server_config

    source, auth, inputs = server.get("source") or {}, server.get("auth") or {}, server.get("inputs") or []
    if (server.get("bundle") or source.get("marketplace") in ("official", "curated") or source.get("kind") == "plugin"
            or auth.get("mode") == "oauth"):
        return server
    local = normalize_server_config(name, server)["transport"] == "stdio"
    kind, field = ("env", "env") if local else ("header", "headers")
    asked = auth.get("bindings") or [{"kind": "input", "name": item["key"], "key": item["key"]}
                                     for item in inputs if item.get("secret")]
    places = {item.get("name") for item in inputs if item.get("target") == kind}
    gone = []
    for value_name, value in (server.get(field) or {}).items():
        item = {"kind": kind, "name": value_name, "key": key_of(value_name), "prefix": ""}
        if (value != "" or value_name in places or (before is not None and not before[field].get(value_name))
                or len(asked) + len(gone) == 16 or item["key"] in {other["key"] for other in [*asked, *gone]}):
            continue
        with contextlib.suppress(McpAuthError):  # A name no key may have (PATH).
            validate_metadata({"mode": "api_key", "bindings": [item]})
            gone.append(item)
    if not gone:
        return server
    names = {item["name"] for item in gone}
    kept = {**server, field: {key: value for key, value in server[field].items() if key not in names}}
    bound = auth.get("binding") or binding(name, normalize_server_config(name, {**kept, "auth": None}))
    kept["auth"] = {**auth, "mode": "api_key", "credential_ref": auth.get("credential_ref") or uuid4().hex,
                    "binding": bound, "bindings": [*asked, *gone]}
    return kept


def _blanked(values: Any, known: set[str] = frozenset()) -> dict[str, Any] | None:
    """Headers or variables without their values. One stays only when it is no more than places for what the app asks
    for, *known*, and the way to send it: any other name or text could be a password. In a shape of its own (a list, a
    text) nothing stays."""
    if not isinstance(values, dict):
        return None if values is None else {}

    def stays(value: Any) -> bool:
        names = set(_DECLARED.findall(value)) if isinstance(value, str) else set()
        return bool(names) and names <= known and _DECLARED.sub("", value).strip(": ").lower() in _WAYS
    return {name: value if stays(value) else "" for name, value in values.items()}


def _copied(value: Any) -> Any:
    """One of Row-Bot's own fields: its identities stay, and what it copied from the settings is cleaned."""
    if isinstance(value, list):
        return [_copied(inner) for inner in value]
    if not isinstance(value, dict):
        return value
    kept = {}
    for key, inner in value.items():
        if key in _NEVER_TYPED:
            kept[key] = "" if key in ("name", "key") and isinstance(inner, (dict, list)) else inner
        elif key in _TYPED:
            kept[key] = _clean(inner)
        elif key in _VALUES or _names_a_key(key):
            kept[key] = _clean(inner, key)
        else:
            kept[key] = _copied(inner)
    return kept


def _clean(value: Any, name: str = "") -> Any:
    """*value* without its keys. *name* is what it is saved under, or the flag before it."""
    if isinstance(value, dict):
        if name.lower() in ("header", *_VALUES):
            return _blanked(value)
        return {key: _clean(inner, str(key)) for key, inner in value.items()}
    if isinstance(value, list):
        return [_clean(inner, name) for inner in value] if _names_a_key(name) else _arguments(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return PLACEHOLDER if _names_a_key(name) and not _a_number(name, str(value)) else value
    if not isinstance(value, str) or not value or _elsewhere(value):
        return value
    if _names_a_key(name):
        return _key(value, name)
    if name.lower() in _USERS and (user := _user(value)):
        return user
    if _an_id(name, value):
        return value
    try:
        return _text(value, name)
    except _Unclear:
        return PLACEHOLDER if _mentions_a_key(value) else value


def _arguments(values: list[Any]) -> list[Any]:
    """A start command's arguments: one that follows a flag named like a key is the key."""
    cleaned, flag = [], ""
    for value in values:
        text = value if isinstance(value, str) else ""
        cleaned.append(_clean(value, "" if _FLAG_LIKE.fullmatch(text) else flag))
        flag = _flag(text)
    return cleaned


def _flag(text: str) -> str:
    """The name in a flag whose value comes next (``--api-key``, Windows' ``/apikey``), or ""."""
    found = _FLAG.fullmatch(text)
    if found:
        return found[1]
    return text[1:] if text.startswith("/") and _NAME.fullmatch(text, 1) and _names_a_key(text[1:]) else ""


# What a name or a value says about itself.

def _names_a_key(name: str) -> bool:
    return bool(name) and (secretish(name) or _SIGNS_IN.fullmatch(name) is not None)


def _a_number(name: str, value: str) -> bool:
    """A setting that is a number, never a key: a short one, or how many tokens."""
    return bool(_SMALL.fullmatch(value) or name.lower().endswith("tokens") and _COUNTED.fullmatch(value))


def _an_id(name: str, value: str) -> bool:
    """A GUID or a commit whose name says it is one: ``/orgs/<GUID>``, ``--commit <hash>``."""
    return bool(_GUID.fullmatch(value) and _PLACES.fullmatch(name) or _COMMIT.fullmatch(value) and _COMMITS.fullmatch(name))


def _elsewhere(value: str) -> bool:
    """Whether *value* is no more than names of values kept elsewhere, and the way to send them (``Bearer {key}``)."""
    left, names = _ELSEWHERE.subn("", value)
    return names > 0 and (left + " ").strip(": ").lower() in _WAYS


def _is_a_file(value: str) -> bool:
    """Where a file with a key is, not the key."""
    if value.startswith("~/"):
        return True
    if _FILE_START.match(value):
        end = value[max(value.rfind("/"), value.rfind("\\")) + 1:]
        return bool(_FILE_END.fullmatch(end[max(end.rfind("."), 0):])) or value.startswith(("/run/", "/etc/"))
    return value.lower().endswith(_KEY_FILES)


def _key(value: str, name: str) -> str:
    """The value of something named like a key."""
    if value.lower() in _CHOICES or _a_number(name, value) or _is_a_file(value):
        return value
    way = _WAY.match(value)
    return (way[0] if way else "") + PLACEHOLDER


def _user(value: str) -> str:
    """``user:password`` without the password; "" when it is neither (``1000:1000``, a drive, an address)."""
    user, colon, password = value.partition(":")
    place = password.startswith("//") or len(user) == 1 and password[:1] in ("/", "\\")
    if not colon or not password or place or _elsewhere(password) or (user.isdigit() and password.isdigit()):
        return ""
    return user + colon + PLACEHOLDER


def _is_words(text: str, *between: str) -> bool:
    """A package's or a workspace's name: words, each with a number at most. A known kind of key never is one."""
    for sign in between:
        text = text.replace(sign, "-")
    pieces = [piece for piece in text.replace("_", "-").split("-") if piece]
    others = [piece for piece in pieces if not _WORD.fullmatch(piece)]  # One may be a short name of its own (``n8n``).
    return len(pieces) > 2 and not _KNOWN_KIND.match(text) and (not others or len(others) == 1 and len(others[0]) < 5)


def _is_a_key(value: str) -> bool:
    if _BASE64.fullmatch(value) and not _is_words(value.rstrip("=")) or _BOT.fullmatch(value):
        return True
    return any(secret_segment(part) and not _is_words(part) for part in value.replace(":", ".").split("."))


def _mentions_a_key(value: str) -> bool:
    return any(_names_a_key(found[0]) or _is_a_key(found[0]) for found in _NAME.finditer(_ELSEWHERE.sub("", value)))


# Taking a text apart.

def _text(value: str, name: str = "") -> str:
    if (found := _BEFORE_JSON.match(value)) or value.lstrip()[:1] in ("{", "["):
        start = found.end() if found else 0
        label = value[:start].rstrip().strip("-:=") or name
        if _names_a_key(label):
            return value[:start] + PLACEHOLDER
        return value[:start] + _json(value[start:], label)
    if found := _GO_DATABASE.fullmatch(value):
        return found[1] + PLACEHOLDER + found[2]
    if _SCHEME.match(value):
        kept = _address(value)
        return _line(kept) if re.search(r"\s", kept) else kept
    if (line := _database_line(value)) is not None:
        return line
    if (way := _WAY.match(value)) and way[1].lower() != "token" and not re.search(r"\s", value[way.end():]):
        return way[0] + PLACEHOLDER
    if (label := _LABEL.match(value)) and _names_a_key(label[1]):
        after = value[label.end():]
        rest = after.lstrip()
        if rest[:1] == ":" or (rest[:1] == "=" and not re.search(r"\s", after.strip())):
            # The whole of it: a header's value, or a password with a sign in it.
            if not any(sign in rest for sign in "'\";&|"):
                begin = len(value) - len(rest[1:].lstrip())
                return value[:begin] + _clean(value[begin:], label[1])
    if name.lower() in ("header", "headers") and (sent := re.match(r"[A-Za-z0-9_-]+:\s*", value)):
        if any(_names_a_key(part) for part in re.split(r"[-_]", sent[0].rstrip(": "))):  # ``X-Auth-User: …``
            return sent[0] + _clean(value[sent.end():], "authorization")
    return _line(value)


def _json(value: str, name: str) -> str:
    for escaped in (False, True):
        try:
            read = json.loads(value.replace('\\"', '"') if escaped else value)
        except (ValueError, RecursionError):
            continue
        try:
            kept = _clean(read, name)
        except RecursionError:
            break
        if kept == read:
            return value
        text = _with_values(value.replace('\\"', '"') if escaped else value, read, kept)
        return text.replace('"', '\\"') if escaped else text
    _unclear()


def _with_values(text: str, read: Any, kept: Any) -> str:
    """The JSON *text* with the values that changed between *read* and *kept*, and every other letter as it was."""
    before, after = _values(read, []), _values(kept, [])
    parts = [part for part in _JSON_PART.finditer(text) if not part[1]]
    if not len(before) == len(after) == len(parts):  # A name given twice, or headers in a form of their own.
        return json.dumps(kept, ensure_ascii=False)
    pieces, at = [], 0
    for part, was, now in zip(parts, before, after):
        if was != now:
            pieces += [text[at:part.start()], json.dumps(now, ensure_ascii=False)]
            at = part.end()
    return "".join(pieces) + text[at:]


def _values(value: Any, found: list[Any]) -> list[Any]:
    if isinstance(value, (dict, list)):
        for inner in value.values() if isinstance(value, dict) else value:
            _values(inner, found)
    else:
        found.append(value)
    return found


def _unclear() -> NoReturn:
    raise _Unclear


def _database_line(value: str) -> str | None:
    """``Server=db;User Id=jo;Password=…;`` without the password; None when *value* isn't such a line."""
    if ";" not in value:
        return None
    parts = _split_line(value) or value.split(";")
    if not all(_NAME.match(part.lstrip()) and "=" in part for part in parts if part.strip()):
        return None
    cleaned = []
    for part in parts:
        name, given, inner = part.partition("=")
        if not _names_a_key(name.strip().replace(" ", "_")):
            if any(sign in name for sign in "'\"&|:") or re.search(r"\s\S*[:=]", inner):
                return None  # A command after all.
            cleaned.append(name + given + (_clean(inner) if inner else ""))
            continue
        typed = inner.strip()
        start, _typed, end = inner.partition(typed) if typed else (inner, "", "")
        cleaned.append(name + given + start + _clean(typed, "password") + end)
    return ";".join(cleaned)


def _split_line(value: str) -> list[str]:
    """The parts between semicolons, a value in quotes kept whole; [] when a quote stays open."""
    parts, start, quote, before = [], 0, "", ""
    for at, sign in enumerate(value):
        if quote:
            quote = "" if sign == quote else quote
        elif sign in "'\"" and before == "=":
            quote = sign
        elif sign == ";":
            parts.append(value[start:at])
            start = at + 1
        before = sign if not sign.isspace() else before
    return [] if quote else [*parts, value[start:]]


def _words(value: str) -> list[tuple[str, str]]:
    """The words of a command line, each with the blanks after it; what is in quotes is part of its word."""
    found, start, at, end = [], 0, 0, len(value)
    while at < end:
        sign = value[at]
        if sign.isspace():
            word, blanks = value[start:at], at
            while at < end and value[at].isspace():
                at += 1
            found.append((word, value[blanks:at]))
            start = at
            continue
        if sign == '"' or sign == "'" and not _is_apostrophe(value, start, at):
            at += 1
            while at < end and value[at] != sign:
                at += 2 if sign == '"' and value[at] == "\\" else 1
            if at >= end:
                _unclear()
        at += 1
    return [*found, (value[start:], "")] if start < end else found


def _is_apostrophe(text: str, start: int, at: int) -> bool:
    """Whether the ``'`` belongs to a word (``Jo's``) that began at *start*; in ``-H'…'`` it opens a quote."""
    return at > start and text[at - 1].isalnum() and text[start] != "-"


def _has_quotes(word: str) -> bool:
    return '"' in word or any(not _is_apostrophe(word, 0, found.start()) for found in re.finditer("'", word))


def _line(value: str) -> str:
    """A command in one line, or a single argument: the same rules for each of its words."""
    cleaned, name, before = [], "", ""
    for word, blanks in _words(value):
        if word in ("=", ":"):  # ``PASSWORD = …``
            name = label[1] if (label := _LABEL.fullmatch(before)) and _names_a_key(label[1]) else name
        if word in ("=", ":") or name and _WAY.fullmatch(word + " "):
            cleaned.append(word + blanks)  # ``Authorization: Bearer …``: the key is still to come.
            continue
        before = word
        if _FLAG_LIKE.fullmatch(word):
            name = ""
        cleaned.append(_word(word, name) + blanks)
        name = _flag(word) or (label[1] if word[-1:] in (":", "=") and (label := _LABEL.fullmatch(word.rstrip(":=")))
                               and _names_a_key(label[1]) else "")
    return "".join(cleaned)


def _word(word: str, name: str) -> str:
    body = word.rstrip(";&|.,)!?" if word[:1] in ("'", '"') else ";&|")
    end = word[len(body):]
    if not body:
        return word
    if body[0] in "'\"" and (inner := _in_quotes(body)) is not None:
        return _quoted(body, inner, name) + end
    if name:
        kept = _clean(body, name) if not _has_quotes(body) else None
        if kept is not None:
            return kept + end
        if _names_a_key(name):
            return PLACEHOLDER + end
    # ``name=value``, ``name:value``, one after another.
    start = 0
    for sign in re.finditer(r"[:=;&|]", body):
        if _SCHEME.match(body, start):
            break
        piece, start = body[start:sign.start()], sign.end()
        if sign[0] not in ":=":
            if _has_quotes(piece):
                _unclear()
            continue
        label = _LABEL.fullmatch(piece)
        if label and label[1].lower() == "env":
            continue
        rest = body[start:]
        if label and rest and _names_a_key(label[1]):
            return body[:start] + _value(rest, label[1]) + end
        if label and label[1].lower() in _USERS and sign[0] == "=" and (user := _user(rest)):
            return body[:start] + user + end
        if label and _an_id(label[1], rest):
            return word
        if rest[:1] in ("'", '"'):
            return body[:start] + _value(rest, "") + end
    if _SCHEME.match(body, start):
        if _has_quotes(body):
            _unclear()
        return body[:start] + _address(body[start:]) + end
    if _has_quotes(body):
        _unclear()
    return _pieces(body) + end


def _pieces(body: str) -> str:
    """What is left of a word once nothing in it has a name: each piece may be a key by itself."""
    if _BASE64.fullmatch(body):
        return PLACEHOLDER
    parts = re.split(r"([=;&|])", body)
    parts[::2] = [PLACEHOLDER if _is_a_key(part) else part for part in parts[::2]]
    return "".join(parts)


def _value(rest: str, name: str) -> str:
    """What follows a name and its sign inside a word."""
    if rest[:1] in ("'", '"'):
        inner = _in_quotes(rest)
        if inner is None:
            _unclear()
        return _quoted(rest, inner, name)
    return _clean(rest, name)


def _in_quotes(word: str) -> str | None:
    """What is between a word's quotes; None when they are not around the whole of it."""
    quote, at = word[0], 1
    while at < len(word) and word[at] != quote:
        at += 2 if quote == '"' and word[at] == "\\" else 1
    return word[1:-1] if at == len(word) - 1 else None


def _quoted(word: str, inner: str, name: str) -> str:
    escaped = word[0] == '"' and '\\"' in inner
    read = inner.replace('\\"', '"') if escaped else inner
    kept = _clean(read, name)
    return word if kept == read else word[0] + (kept.replace('"', '\\"') if escaped else kept) + word[0]


# Links.

def _address(value: str) -> str:
    """A link or a database's address: no password, no key in its path, its query or its end. Its host stays: what
    looks random there is mostly which server it is."""
    scheme, _, rest = value.partition("://")
    web = scheme.lower().endswith(("http", "https"))
    account, rest = _account(rest, web=web)
    if user_info := account[:-1]:
        user, colon, password = user_info.partition(":")
        if colon and not _elsewhere(password):
            account = user + ":" + PLACEHOLDER + "@"
        elif not colon and not _elsewhere(user) and (web and user != "git" or _is_a_key(user)):
            account = PLACEHOLDER + "@"  # Alone before a web address it is a key; before a database's, its user.
    rest, hash_sign, end = rest.partition("#")
    rest, mark, query = rest.partition("?")
    host, *path = rest.split("/")
    place, sign, options = host.partition(";")  # ``sqlserver://db:1433;password=…``
    cleaned = [place + sign + _pairs(options)]
    for before, segment in zip([host, *path], path):
        cleaned.append(segment if _an_id(before, segment) else _pairs(segment))
    return "".join((scheme, "://", account, "/".join(cleaned), mark, _pairs(query), hash_sign, _pairs(end)))


def _pairs(text: str) -> str:
    return "".join(_pair(part) for part in re.split(r"([;&])", text))


def _account(rest: str, *, web: bool) -> tuple[str, str]:
    """``user:password@`` and what follows it. A password as typed can have the signs that end a host in it."""
    end = min((at for sign in "/?#" if (at := rest.find(sign)) >= 0), default=len(rest))
    head = rest[:end]
    at = head.rfind("@")
    if at < 0 and ":" not in head:
        return "", rest
    port = head.rpartition(":")[2]
    if at < 0 and (port.isdigit() or not port or "]" in port or _elsewhere(port)):  # A host and its port, or a password of digits.
        at = -1 if web else rest.partition("?")[0].rfind("@")
    elif at < 0 or not web:
        at = max(at, (rest if at < 0 else rest.partition("?")[0]).rfind("@"))
    return rest[:at + 1], rest[at + 1:]


def _pair(pair: str) -> str:
    """One ``name=value`` of a link, read as the server reads it."""
    name, given, value = pair.partition("=")
    if not value.strip("="):
        return PLACEHOLDER if _is_a_key(unquote(pair)) else pair
    named, read = unquote(name).replace("[", "_").rstrip("]"), unquote(value)
    if _elsewhere(read) or _an_id(named, read):
        return pair
    signs = _WITH_SIGNS.fullmatch(read.rstrip("=")) and secret_segment(re.sub(r"[+/]", "", read.rstrip("="))) \
        and re.search(r"[A-Z]", read) and re.search(r"[a-z]", read) and not _is_words(read, "+", "/")
    if _names_a_key(named):
        return pair if _key(read, named) == read else name + given + PLACEHOLDER
    if _is_a_key(read) or signs:
        return name + given + PLACEHOLDER
    return name + given + (_address(read) if _SCHEME.match(read) and _address(read) != read else value)
