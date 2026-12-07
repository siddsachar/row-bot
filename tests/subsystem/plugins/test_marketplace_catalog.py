"""The Row-Bot marketplace in Apps: a catalog update reads its index, and its plugins are then found (G30)."""

from __future__ import annotations

import pytest

from row_bot.integrations import catalogs
from tests.helpers.registry import search_catalog

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

INDEX = {
    "schema_version": 2, "generated": "", "source": "https://github.com/example/row-bot-plugins",
    "plugins": [{
        "id": "rss-reader", "name": "RSS Reader", "version": "1.0.0",
        "description": "Subscribe to and read RSS and Atom feeds.",
        "author": {"name": "Tester", "github": "tester"}, "tags": [],
        "path": "plugins/rss-reader", "archive_url": "", "checksum": "sha256:" + "0" * 64,
        "provides": {"native_tools": 1, "mcp_servers": 0, "channels": 0, "skills": 1},
        "permissions": ["network"], "min_row_bot_version": "0.0.0", "changelog_url": "",
    }],
}


def plugin_names(query: str) -> list[str]:
    return [row["name"] for row in search_catalog(query=query, kind="plugin")["items"]]


def test_a_new_profile_lists_the_marketplaces_plugins_once_catalogs_are_updated(plugin_modules, monkeypatch):
    marketplace = plugin_modules["marketplace"]
    fetched = []
    monkeypatch.setattr(marketplace, "_fetch_from_url", lambda url: fetched.append(url) or dict(INDEX))

    assert plugin_names("RSS") == [] and fetched == [], "nothing saved yet, and a search alone fetches nothing"

    assert catalogs.update("native", wait=True)["state"] == "done"
    assert len(fetched) == 1
    assert plugin_names("RSS") == ["RSS Reader"]


def test_search_online_catalogs_reads_the_marketplace_again(plugin_modules, monkeypatch):
    from row_bot.plugins import hermes_catalog

    marketplace = plugin_modules["marketplace"]
    monkeypatch.setattr(marketplace, "_fetch_from_url", lambda url: dict(INDEX))
    monkeypatch.setattr(hermes_catalog, "read_catalog", lambda **_kwargs: {
        "entries": [], "status": "live", "message": "", "fetched_at": 1})

    assert [row["name"] for row in search_catalog(query="RSS", kind="plugin", refresh=True)["items"]] == ["RSS Reader"]
