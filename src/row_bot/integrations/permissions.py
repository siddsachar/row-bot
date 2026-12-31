"""What an app's sign-in lets Row-Bot do, as names and words a person can read.

A sign-in asks a service for scopes, and the person (or their admin) may allow only some of them. The names asked
for and granted are kept on the saved connection, bound to that sign-in's credential reference: names only, never a
token. A reviewed way (``apps.way_of``) says what each of its scopes means and whether it only reads; a scope it
doesn't name keeps the rule in ``mcp_client.auth``: one Row-Bot can't place counts as a change.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
import re
from typing import Any

from row_bot.integrations import apps, facts
from row_bot.mcp_client.safety import sanitize_name_component

RECORD = "sign_in_scopes"  # The saved connection's key; an older Row-Bot keeps it without reading it.
LIMIT = 200
_NAME = re.compile(r"[\x21\x23-\x5B\x5D-\x7E]{1,256}")  # RFC 6749, 3.3.
# Words of a label or a tool's name that don't say what it is about.
_SAYS_NOTHING = frozenset("make change design delete create generate add update set use see get list new your and with the for "
                          "from who what thing account credit to of in on it is an my or by as at".split())
_ACCOUNT = {"openid": "Know who you are", "profile": "See your name", "email": "See your email address",
            "offline_access": "Stay signed in", "refresh_token": "Stay signed in"}


def names(value: object, secrets: Iterable[str] = ()) -> list[str]:
    """The scope names in what a service listed or granted, each once. Some separate them with commas (GitHub).
    Anything that isn't a scope name, or carries one of ``secrets`` (a token a service misplaced), is left out."""
    parts = re.split(r"[\s,]+", value) if isinstance(value, str) else value if isinstance(value, list) else []
    hidden = [secret for secret in secrets if len(secret) >= 8]
    found = dict.fromkeys(part for part in parts if isinstance(part, str) and _NAME.fullmatch(part)
                          and not any(secret in part for secret in hidden))
    return list(found)[:LIMIT]


def record(ref: str, asked: list[str], granted: list[str], *, reads_only: bool = False) -> dict | None:
    """What a finished sign-in keeps on its connection, or None when the service named no scopes at all.
    ``reads_only``: it asked for the reads alone, of all the service lists."""
    return ({"credential_ref": ref, "asked": asked, "granted": granted, **({"reads_only": True} if reads_only else {})}
            if asked or granted else None)


def asked_reads_only(cfg: Mapping[str, Any]) -> bool | None:
    """Whether the sign-in this connection uses asked for the reads alone, whatever it was given: signing in again
    never asks for less than it did. None when it kept no names (an earlier Row-Bot signed in)."""
    return None if saved(cfg) is None else cfg[RECORD].get("reads_only") is True


def saved(cfg: Mapping[str, Any]) -> tuple[list[str], list[str]] | None:
    """The names asked for and granted by the sign-in this connection uses now; None when it kept none (an earlier
    Row-Bot signed in) or they belong to another sign-in."""
    kept, ref = cfg.get(RECORD), (cfg.get("auth") or {}).get("credential_ref")
    if not isinstance(kept, dict) or not ref or kept.get("credential_ref") != ref:
        return None
    asked, granted = names(kept.get("asked")), names(kept.get("granted"))
    return (asked, granted) if asked or granted else None


def _way(cfg: Mapping[str, Any]) -> tuple[apps.App, apps.Way] | None:
    """The app and the reviewed way of what a connection really uses: an address left beside a local program's
    command is never used, so it can't lend that program an app's rules."""
    return apps.way_of(facts._in_use(dict(cfg)))


def app_id(cfg: Mapping[str, Any]) -> str:
    """The catalog's app a connection really is, by the address it reaches or the package it runs, never by the name or
    the catalog record saved with it; "" for any other."""
    found = apps.match(apps.recipe_refs(facts._in_use(dict(cfg))))
    return found.id if found else ""


def declared(cfg: Mapping[str, Any]) -> dict[str, Any]:
    """The scopes the connection's own reviewed way describes (name, label, reads), by name."""
    found = _way(cfg)  # The app and its way.
    return {scope.name: scope for scope in found[1].scopes} if found else {}


def reads(cfg: Mapping[str, Any]) -> dict[str, bool]:
    """Whether each scope the reviewed way describes only reads."""
    return {name: bool(scope.reads) for name, scope in declared(cfg).items()}


def _covers(scope: Any, tool_name: str) -> bool:
    """Whether a scope is what lets this tool work: the way names the tool (or how its name starts), or the tool's
    name holds the scope's ("text_to_speech")."""
    words = "_" + sanitize_name_component(tool_name) + "_"
    return ("_" + sanitize_name_component(scope.name) + "_" in words
            or any(words.startswith("_" + sanitize_name_component(tool) + "_") for tool in scope.tools))


def _things(text: str) -> set[str]:
    """What a label or a tool's name is about, one word each: "Make images and video" -> {"image", "video"}."""
    words = {word.removesuffix("s") for word in sanitize_name_component(text).split("_")}
    return {word for word in words if len(word) > 1 and word not in _SAYS_NOTHING}


def _known(cfg: Mapping[str, Any], tool_name: str) -> list:
    if not facts._in_use(dict(cfg)).get("url"):
        return []  # A local way is known by its package's name alone, which is too little to ask less often.
    return [scope for scope in declared(cfg).values() if _covers(scope, tool_name)]


def _likely(cfg: Mapping[str, Any], tool_name: str) -> list:
    """The permissions a tool the way doesn't place most likely needs, by what its name and their labels are about
    ("create_speech", "Make speech"). A guess: it may only make a tool ask more often, or let one the person ticked
    ask every time; it never lets a tool ask less often."""
    if not facts._in_use(dict(cfg)).get("url") or _known(cfg, tool_name):
        return []
    about = _things(tool_name) - _things(getattr(_way(cfg)[0], "name", "") if declared(cfg) else "")
    shared = [(len(about & _things(scope.label)), scope) for scope in declared(cfg).values() if not scope.reads]
    most = max((count for count, _ in shared), default=0)
    return [scope for count, scope in shared if count and count == most]


def _spending(cfg: Mapping[str, Any], tool_name: str) -> list:
    return [scope for scope in _known(cfg, tool_name) or _likely(cfg, tool_name) if scope.spends]


def spending(cfg: Mapping[str, Any], tool_name: str, effect: str = "unknown") -> str:
    """What a tool that uses the account's credits says about it ("Uses your ElevenLabs credits: make speech."), or
    "": only the connection's own reviewed way says so, never the server. A tool that changes something says so also
    when the way doesn't place it and it only looks like one that does: it asks more often, never less."""
    changes = effect == "mutation"
    found = [scope for scope in _known(cfg, tool_name) if scope.spends and (changes or not scope.changes)]
    if found:
        return f"Uses your {_way(cfg)[0].name} credits: {_inside(label(found[0].name, declared(cfg)))}."[:256]
    return said(cfg, tool_name, effect) if changes and _likely(cfg, tool_name) else ""


def said(cfg: Mapping[str, Any], tool_name: str, effect: str) -> str:
    """What a tool's card says about credits when Row-Bot can only guess that it uses them, from its name or because
    the server doesn't say what it does. Words alone: they never decide how often a tool asks."""
    if effect in {"read_only", "interaction"} or not _spending(cfg, tool_name):
        return ""
    return f"This may use your {_way(cfg)[0].name} credits."[:256]


def may_spend(cfg: Mapping[str, Any], tool_name: str) -> bool:
    """Whether the connection's sign-in was given the permission this tool uses credits with."""
    kept, scopes = saved(cfg), _spending(cfg, tool_name)
    have = {name.casefold() for name in kept[1]} if kept else set()
    return any(_covered(scope.name, have) for scope in scopes)


def uses(cfg: Mapping[str, Any], tool_name: str, chosen: Iterable[str]) -> bool:
    """Whether a tool uses credits with one of these permissions."""
    return any(scope.name in chosen for scope in _spending(cfg, tool_name))


def ticked(cfg: Mapping[str, Any]) -> list[str]:
    """The credit-using permissions this connection's last sign-in asked for: signing in again keeps them."""
    kept, known = saved(cfg), declared(cfg)
    return [name for name in (kept[0] if kept else []) if name in known and known[name].spends]


def offered(cfg: Mapping[str, Any]) -> list[dict]:
    """What the reviewed way's sign-in can allow, for the sheet a person agrees to before signing in; [] when the
    way describes none, or its recipe always asks for the same."""
    if (cfg.get("source") or {}).get("oauth_scope"):
        return []
    known = declared(cfg)
    return [{"name": scope.name, "label": label(scope.name, known),
             "kind": "spends" if scope.spends else "changes" if not scope.reads
                     else "account" if scope.name.lower() in _ACCOUNT else "reads"} for scope in known.values()][:64]


def makes(cfg: Mapping[str, Any]) -> bool:
    """Whether the app's main job is making or changing things, so looking things up alone can't do it. Only its
    reviewed way says so, never the server: the sheet then opens on the choice that can."""
    found = _way(cfg)
    return bool(found) and found[1].makes is True


def paid(cfg: Mapping[str, Any]) -> str:
    """What this connection's sign-in lets it use credits for, in the reviewed way's words ("make speech and design
    new voices"); "" when nothing."""
    kept, known = saved(cfg), declared(cfg)
    have = {name.casefold() for name in kept[1]} if kept else set()
    return _some([scope for scope in known.values() if scope.spends and _covered(scope.name, have)], known, "and", "more")


def beyond(cfg: Mapping[str, Any]) -> str:
    """What this connection's sign-in doesn't let it do, in the reviewed way's words ("make speech, design new
    voices or make images and video"), what uses credits first; "" when nothing says."""
    kept, known = saved(cfg), declared(cfg)
    have = {name.casefold() for name in kept[1]} if kept else set()
    missing = sorted((scope for scope in known.values() if not scope.reads and not _covered(scope.name, have)),
                     key=lambda scope: not scope.spends)
    return _some(missing, known, "or", "make other changes")


def _some(scopes: list, known: Mapping[str, Any], word: str, rest: str) -> str:
    """The first three in words, and ``rest`` for any others: never as if these were all."""
    words = [_inside(label(scope.name, known)) for scope in scopes[:3]] + ([rest] if len(scopes) > 3 else [])
    return f" {word} ".join(part for part in (", ".join(words[:-1]), words[-1]) if part) if words else ""


def _inside(text: str) -> str:
    """A label inside a sentence: "Make speech" -> "make speech", with a name kept as it is ("API keys")."""
    return text if text[1:2].isupper() else text[:1].lower() + text[1:]


def mark_spending(cfg: dict) -> None:
    """Mark the accepted tools that only read, by what the server says, or that change something, and that the
    reviewed way says use credits: a connection accepted before its way said so follows it from then on. Only ever
    stricter: a tool Row-Bot couldn't place keeps asking every time until the person accepts it again."""
    for name, row in ((cfg.get("tools") or {}).get("catalog") or {}).items():
        if (isinstance(row, dict) and row.get("effect") in {"read_only", "interaction", "mutation"}
                and not row.get("destructive") and spending(cfg, name, row["effect"])):
            row["spends"] = True


def label(name: str, known: Mapping[str, Any]) -> str:
    """A scope in words: the reviewed way's, else its own name's ("text_to_speech" -> "Text to speech")."""
    found = known.get(name)
    if found is not None and found.label:
        return found.label[:128]
    if name.lower() in _ACCOUNT:
        return _ACCOUNT[name.lower()]
    short = name.rstrip("/").rsplit("/", 1)[-1] if "://" in name else name
    words = " ".join(re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", re.sub(r"[_.:/-]+", " ", short)).split())
    return (words[:1].upper() + words[1:].lower())[:128] or name[:128]


def _covered(name: str, granted: set[str]) -> bool:
    """Whether a scope asked for was granted, also when the service answers with its short name (Microsoft names
    "https://graph.microsoft.com/Mail.Read" as "Mail.Read")."""
    folded = name.casefold()
    return folded in granted or any(folded.endswith("/" + other) or other.endswith("/" + folded) for other in granted)


def view(cfg: Mapping[str, Any], *, changes: bool = True) -> dict | None:
    """What the app's page shows: the permissions its sign-in was given, and those it asked for and wasn't. The
    account's own (who you are, staying signed in) are often left out of a service's answer: never "not allowed". ``needed``: the access chosen for it (``changes``:
    more than looking things up) needs something that's missing."""
    from row_bot.mcp_client.auth import reads_only
    kept = saved(cfg)
    if kept is None:
        return None
    (asked, granted), known = kept, declared(cfg)
    have = {name.casefold() for name in granted}
    missing = [name for name in asked if name.lower() not in _ACCOUNT and not _covered(name, have)]
    reading = reads(cfg)
    return {**{key: [{"name": name, "label": label(name, known)} for name in listed]
               for key, listed in (("allowed", granted), ("not_allowed", missing))},
            "needed": any(changes or reads_only(name, reading) for name in missing)}
