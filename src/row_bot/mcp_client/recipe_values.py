"""The headers and variables an app's own recipe fills in, for a connection that came back from a backup without them.

A backup leaves values out of headers and variables. Backups made before 5.6 also left out the places that the
person's key and settings go to (``Bearer {api_key}``), so the app started without a key that was typed again. What
the recipe says is public and still at hand: in the catalog, in the Registry's list, or in the unpacked bundle or package.

Only the very recipe the person agreed to counts, and only the places of what this connection itself asks for are
filled in. Anything else a recipe set (an address, "look things up only") is never put back unseen: the app then
doesn't start and says what to do.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Any

logger = logging.getLogger(__name__)
LEFT_OUT = "mcp_settings_left_out"
_TARGETS = {"headers": "header", "env": "env"}
_SAME = ("transport", "url", "command", "args", "inputs")
_PLACE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_.-]*)\}")


def with_recipe_values(cfg: dict[str, Any]) -> dict[str, Any]:
    """*cfg* with its empty headers and variables filled in again. ``ValueError(LEFT_OUT)`` when its recipe set one
    that can't be told any more."""
    source, auth = cfg.get("source") or {}, cfg.get("auth") or {}
    sent = {(item.get("kind"), item.get("name")) for item in auth.get("bindings") or []}
    empty = [(field, name) for field, kind in _TARGETS.items() for name, value in (cfg.get(field) or {}).items()
             if value == "" and (kind, name) not in sent]
    if not empty:
        return cfg
    recipe, known = accepted_recipe(cfg), declared(cfg)
    places: dict[tuple, set[str]] = {}
    for item in cfg.get("inputs") or []:
        places.setdefault((item.get("target"), item.get("name")), set()).add("{" + str(item.get("key")) + "}")
    filled = {**cfg, **{field: dict(cfg.get(field) or {}) for field in _TARGETS}}
    for field, name in empty:
        value, own = (recipe.get(field) or {}).get(name), places.get((_TARGETS[field], name), set())
        if value and (names := set(_PLACE.findall(value))) and names <= known:
            filled[field][name] = value
        elif len(own) == 1 and not value:
            filled[field][name] = own.pop()
        elif value or (not recipe and (cfg.get("bundle") or source.get("marketplace") in ("official", "curated"))):
            raise ValueError(LEFT_OUT)
    return filled


def declared(cfg: Mapping[str, Any]) -> set[str]:
    """What this connection asks the person for, and a bundle's own folder."""
    inputs = cfg.get("inputs") if isinstance(cfg.get("inputs"), list) else []
    return {"bundle", *(str(item.get("key")) for item in inputs if isinstance(item, dict))}


def accepted_recipe(cfg: Mapping[str, Any]) -> dict[str, Any]:
    """The recipe this connection was set up from, in the version the person agreed to; {} when it isn't at hand."""
    try:
        return _recipe(cfg)
    except Exception as exc:  # A damaged catalog, list or folder.
        logger.warning("An app's recipe could not be read: %s", type(exc).__name__)
        return {}


def _recipe(cfg: Mapping[str, Any]) -> dict[str, Any]:
    source = cfg.get("source") or {}
    if cfg.get("bundle"):  # Its files are checked against what was agreed to right before it starts.
        from row_bot.mcp_client.packages import bundle_env
        return {"env": env} if (env := bundle_env(dict(cfg))) else {}
    if source.get("kind") == "plugin":  # A package holds its own, checked when it was added.
        from row_bot.plugins.mcp import read_plugin_mcp_child
        return read_plugin_mcp_child(str(source.get("plugin_id")), str(source.get("server_id")), own=True)
    from row_bot.mcp_client import marketplace
    if source.get("marketplace") == "official":
        from row_bot.integrations import index
        found = index.record(str(source.get("registry_name") or ""))
        agreed = source.get("registry_setup_digest")
        same = found is not None and bool(agreed) and (found.metadata or {}).get("setup_digest") == agreed
        return marketplace.entry_to_server_config(found) if same else {}
    if source.get("marketplace") == "curated":
        found = next((entry for entry in marketplace.CURATED_STARTER_CATALOG if entry.id == source.get("id")), None)
        recipe = marketplace.entry_to_server_config(found) if found is not None and found.install else {}
        return recipe if all((recipe.get(key) or None) == (cfg.get(key) or None) for key in _SAME) else {}
    return {}
