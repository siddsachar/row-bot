"""The headers and variables an app's own recipe fills in, for a connection that came back from a backup without them.

A backup leaves values out of headers and variables. Backups made before 5.6 also left out the places that the
person's key and settings go to (``Bearer {api_key}``), so the app started without a key that was typed again. What
the recipe says is public and still at hand: in the catalog, in the Registry's list, or in the unpacked bundle.
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)
_TARGETS = {"headers": "header", "env": "env"}


def with_recipe_values(cfg: dict[str, Any]) -> dict[str, Any]:
    """*cfg* with each empty header or variable as its recipe has it. Only a name the connection has is filled."""
    empty = [(field, name) for field in _TARGETS for name, value in (cfg.get(field) or {}).items() if value == ""]
    if not empty:
        return cfg
    try:
        recipe = _recipe(cfg)
    except Exception as exc:  # A damaged catalog, list or folder: the connection's own declarations still say a lot.
        logger.warning("An app's recipe could not be read: %s", type(exc).__name__)
        recipe = {}
    declared = {(item.get("target"), item.get("name")): "{" + str(item.get("key")) + "}"
                for item in cfg.get("inputs") or [] if isinstance(item, dict)}
    filled = {**cfg, **{field: dict(cfg.get(field) or {}) for field in _TARGETS}}
    for field, name in empty:
        filled[field][name] = (recipe.get(field) or {}).get(name) or declared.get((_TARGETS[field], name), "")
    return filled


def _recipe(cfg: dict[str, Any]) -> dict[str, Any]:
    source = cfg.get("source") or {}
    if cfg.get("bundle"):
        from row_bot.mcp_client.packages import bundle_env
        return {"env": bundle_env(cfg)}
    from row_bot.mcp_client import marketplace
    found = None
    if source.get("marketplace") == "official":
        from row_bot.integrations import index
        found = index.record(str(source.get("registry_name") or ""))
    elif source.get("marketplace") == "curated":
        found = next((entry for entry in marketplace.CURATED_STARTER_CATALOG if entry.id == source.get("id")), None)
    return marketplace.entry_to_server_config(found) if found is not None and found.install else {}
