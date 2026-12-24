"""Which MCP Registry records Row-Bot leaves out of its copy, by rules a person can check.

Two kinds, and nothing else: a record that names no address, package or bundle Row-Bot can set
up, and a record whose publisher already lists the same address or package under another name (the
first one published is kept, and takes the others' titles as words to search for). A record the
app directory refers to, or one by the vendor of an app in it, always stays, and nothing is left out
for being unpopular.

A release applies them to the snapshot it ships (``scripts/trim_catalog.py``) and a person's own
Registry update to what changed, so a record left out of a release does not come back.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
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


def address(entry: MarketplaceEntry) -> str:
    """What connecting would reach or run, whatever its version; "" when Row-Bot can't set the record up."""
    install = entry.install or {}
    if url := str(install.get("url") or ""):
        parts = urlsplit(url)
        return json.dumps([parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), parts.query])
    if url := str((install.get("bundle") or {}).get("url") or ""):
        return json.dumps(["bundle", url])
    if command := install.get("command"):
        return json.dumps([command, *(_VERSION.sub("", str(arg)) for arg in install.get("args") or [])])
    return ""


def listing_key(entry: MarketplaceEntry) -> bytes:
    """The same for every record of one publisher that sets up the same thing; empty when nothing can be set up."""
    where = address(entry)
    return hashlib.sha256(f"{entry.publisher.lower()}\n{where}".encode("utf-8")).digest()[:16] if where else b""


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
