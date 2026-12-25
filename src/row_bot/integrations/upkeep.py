"""Whether a way to connect is still kept up: archived, deprecated, moved, or in early access.

Read from what ships with Row-Bot only (the app directory, the Registry index and its signals), never the network.
A reviewed way decides for itself: a vendor's hosted server is not archived because the repository it came from is.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from row_bot.integrations import apps

ENDED = frozenset({"archived", "deprecated", "moved"})  # Never suggested or leading; adding one is "Install anyway".
FINISHES = frozenset({"continue_setup", "fix", "turn_on"})  # Not worth doing for an ended one that has a successor.
_REGISTRY = "Its publisher marked it deprecated in the MCP Registry."
_REPOSITORY = "Its source repository is archived, so it gets no more updates."


def _state(state: str, note: str, *, since: str = "", no_fixes: bool = False) -> dict:
    return {"state": state, "note": note[:256], "since": since, "no_fixes": no_fixes}


def successor(app: apps.App, way: apps.Way) -> apps.Way | None:
    """The way of the same app that replaces an ended one."""
    return next((other for other in app.ways if way.successor and way.successor in other.refs()), None)


def of_way(app: apps.App, way: apps.Way) -> dict | None:
    """A reviewed way's own state. One replaced by the same kind of server moved (a package's new name); one replaced
    by another kind (a local server by the vendor's hosted one), or that someone else made, ended as its record says."""
    if way.lifecycle == "early_access":
        return _state("early_access", way.note, since=way.since)
    if way.lifecycle not in apps.ENDED:
        return None
    after = successor(app, way)
    moved = after is not None and after.kind == way.kind and not way.made_by
    return _state("moved" if moved else way.lifecycle, way.note, since=way.since, no_fixes=way.no_fixes)


# What may stand in a package's name, its version or a path to it. A path or an address is one word, so never a name.
_WORD = re.compile(r"[\w@./~-]+")
_REGISTRIES = {"npm": frozenset({"bunx", "npm", "npx", "pnpm", "yarn"}), "pypi": frozenset({"pip", "pipx", "pypi", "uv", "uvx"})}


def packages_named(text: str) -> list[tuple[apps.App, apps.Way, dict]]:
    """The ended packages the directory lists that *text* names exactly ("npx -y @stripe/mcp@0.2.5"), each with its app,
    its way and its state. A longer name, a path or an address isn't the package; nor is the same name in the other
    registry when the text says which it means."""
    words = {word.strip(".-/~").casefold() for word in _WORD.findall(text)}
    said = {registry for registry, tools in _REGISTRIES.items() if tools & words}
    # "@stripe/mcp@0.2.5" and "pagerduty-mcp@latest" name the package; PyPI reads "_", "." and "-" as the same.
    names = {word[:1] + word[1:].partition("@")[0] for word in words}
    alike = {re.sub(r"[-_.]+", "-", name) for name in names}
    found = []
    for app in apps.catalog()[0].values():
        for way in app.ways:
            registry, _, name = way.package.partition(":")
            if name and way.lifecycle in apps.ENDED and name.casefold() in (alike if registry == "pypi" else names) and (
                    not said or registry in said) and (state := of_way(app, way)):
                found.append((app, way, state))
    return found


def _way_state(way: apps.Way) -> dict | None:
    return next((of_way(app, way) for app in apps.catalog()[0].values() if way in app.ways), None)


def listed(row: dict, status: str = "") -> dict | None:
    """A catalog entry's state. ``status``: the Registry's word on its record."""
    # A package is its vendor's whoever lists it; a stranger's record of a vendor's address is judged by itself.
    way = (apps.way_at(row["id"], row["canonical_identity"])
           if row["app"] or not row["canonical_identity"].startswith("mcp:endpoint:") else None)
    if way is not None:
        return _way_state(way)
    return _signals(status, row["archived"])


def _signals(status: str, archived: bool) -> dict | None:
    return _state("deprecated", _REGISTRY) if status == "deprecated" else _state("archived", _REPOSITORY) if archived else None


def saved(cfg: Mapping[str, Any]) -> dict | None:
    """A saved connection's state: its reviewed way's, else what its Registry record and repository say."""
    from row_bot.integrations import facts, index
    from row_bot.mcp_client import registry_signals
    found = apps.way_of(cfg)
    if found is not None:
        return of_way(*found)
    source = cfg.get("source") if isinstance(cfg.get("source"), Mapping) else {}
    if source.get("marketplace") != "official":
        return None
    name = str(source.get("registry_name") or "")
    repository = registry_signals.repository(facts.repository(str(source.get("url") or "")))
    return _signals(index.status_of(name) if name else "", bool(repository and repository.archived))


def ended(row: Mapping[str, Any]) -> bool:
    return bool(row.get("upkeep")) and row["upkeep"]["state"] in ENDED
