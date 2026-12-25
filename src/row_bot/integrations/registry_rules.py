"""Which MCP Registry records Row-Bot leaves out of its copy, by rules a person can check.

Two kinds, and nothing else: a record that names no address, package or bundle Row-Bot can set
up, and a record whose publisher already lists the same thing under another name: connecting would
do exactly the same (``setup``). The first one published is kept, and takes the others' titles as
words to search for. A record the
app directory refers to, or one by the vendor of an app in it, always stays, and nothing is left out
for being unpopular.

A release applies them to the snapshot it ships (``scripts/trim_catalog.py``) and a person's own
Registry update to what changed, so a record left out of a release does not come back.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
import hashlib
import json
import re
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from row_bot.integrations import apps

if TYPE_CHECKING:
    from row_bot.integrations.index import Staged
    from row_bot.mcp_client.marketplace import MarketplaceEntry

_VERSION = re.compile(r"(?<=.)(?:@|==)\d[\w.+-]*$")
TITLES = 20  # Other titles a kept record is found by.


def address(install: Mapping) -> str:
    """What connecting would reach or run, whatever its version; "" when Row-Bot can't set it up."""
    if url := str(install.get("url") or ""):
        parts = urlsplit(url)
        return json.dumps([parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), parts.query])
    if url := str((install.get("bundle") or {}).get("url") or ""):
        return json.dumps(["bundle", url])
    if command := install.get("command"):
        return json.dumps([command, *(_VERSION.sub("", str(arg)) for arg in install.get("args") or [])])
    return ""


def setup(install: Mapping | None) -> str:
    """Everything connecting would do, of a record or a saved connection: where, how, what is sent, and what the
    person is asked for. One address can serve another server for each header value, and a record without the key
    another one asks for can't be signed in to. Versions don't count, and neither do the words of a question, unless
    the answer is part of the address or the command: then only they say which server it is."""
    install = install or {}
    where = address(install)
    if not where or (install.get("bundle") or {}).get("url"):  # The bundle itself says how it runs and what it asks.
        return where
    sent = [sorted([name.lower() if field == "headers" else name, value] for name, value in (install.get(field) or {}).items())
            for field in ("headers", "env")]
    asked = sorted([item.get("name", "").lower() if item.get("target") == "header" else item.get("name", ""), item.get("target", ""), bool(item.get("required")), bool(item.get("secret")),
                    item.get("default") or "", list(item.get("choices") or []), item.get("flag") or "",
                    item.get("description") or "" if item.get("target") in {"url_variable", "argument"} else ""]
                   for item in install.get("inputs") or [])
    return json.dumps([install.get("transport", ""), where, *sent, asked])


def listing_key(entry: MarketplaceEntry) -> bytes:
    """The same for every record of one publisher that sets up the same thing; empty when nothing can be set up.
    One its publisher ended is no copy of a live one: it must not take that one's place, and it stays so that whoever
    connected it is told (``upkeep.saved``)."""
    what = setup(entry.install)
    ended = "\ndeprecated" if (entry.metadata or {}).get("status") == "deprecated" else ""
    return hashlib.sha256(f"{entry.publisher.lower()}\n{what}{ended}".encode("utf-8")).digest()[:16] if what else b""


def connected_as(saved: Mapping, entry: MarketplaceEntry) -> bool:
    """Whether a saved connection is what connecting this record would make, though it was added from another record
    of the same publisher (one a later release leaves out)."""
    from row_bot.mcp_client.marketplace import entry_to_server_config
    source = saved.get("source") or {}
    if source.get("marketplace") != "official" or str(source.get("publisher") or "").lower() != entry.publisher.lower():
        return False
    try:
        return setup(saved) == setup(entry_to_server_config(entry)) != ""
    except ValueError:  # Row-Bot can't set this record up.
        return False


def in_directory(entry: MarketplaceEntry) -> bool:
    """Whether the app directory refers to this record (by its name, its namespace, or what it sets up), or an
    app's own vendor published it."""
    refs = apps.registry_refs((entry.metadata or {}).get("canonical_name", ""))
    return apps.match(refs + apps.recipe_refs(entry.install)) is not None or any(
        apps.verified(app, refs) for app in apps.catalog()[0].values())


def _title(entry: MarketplaceEntry) -> str:
    """The name its card shows: its title, else the server's part of its Registry name."""
    name = (entry.metadata or {}).get("canonical_name", "")
    return name.rpartition("/")[2] if entry.name == name else entry.name


def with_titles(entry: MarketplaceEntry, titles: Iterable[str]) -> MarketplaceEntry:
    """The record, also found by the titles of the ones left out for it."""
    from dataclasses import replace
    others = sorted({*titles, *(entry.metadata or {}).get("also", ())} - {_title(entry)})[:TITLES]
    return replace(entry, metadata={**(entry.metadata or {}), **({"also": others} if others else {})})


def settle(kept: Iterable[MarketplaceEntry], changed: Staged, first: Callable[[str], int]) -> dict[str, set[str]]:
    """Take out of ``changed`` what isn't kept beside the records already there. Returns the names left out, by reason.

    A record already there was published first, so it stays. Among new ones the first published stays, as far
    as ``first`` (a name's first publish time, 0 when unknown) can tell."""
    from row_bot.integrations.index import canonical
    unusable, copies = set(), set()
    for name in changed.keyed(b""):
        if not in_directory(changed[name]):
            del changed[name]
            unusable.add(name)

    def leave_out(lead: MarketplaceEntry, others: Iterable[str], titles: Iterable[str] = ()) -> None:
        found = set(titles)
        for name in others:
            entry = changed[name]
            if name != canonical(lead) and not in_directory(entry):
                found |= {_title(entry), *(entry.metadata or {}).get("also", ())}
                del changed[name]
                copies.add(name)
        if found - {_title(lead)}:
            changed[canonical(lead)] = with_titles(lead, found)
    for old in kept:
        name = canonical(old)
        if name in unusable or name in copies:
            continue
        now = changed.get(name) or old
        key = listing_key(now)
        same = now is not old and key == listing_key(old)  # Updated in place: it is still found by the others' titles.
        if key:
            leave_out(now, changed.keyed(key), (old.metadata or {}).get("also", ()) if same else ())
    for names in changed.shared():
        entries = {name: changed[name] for name in names}
        lead = min(names, key=lambda name: (not in_directory(entries[name]), first(name) or float("inf"),
                                            (entries[name].metadata or {}).get("updated_at", ""), name))
        leave_out(entries[lead], names)
    return {"nothing_to_set_up": unusable, "same_address": copies}
