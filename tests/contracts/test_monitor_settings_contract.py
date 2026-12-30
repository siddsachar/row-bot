"""Monitor's checks open real Settings pages and rows (5.6).

Read with the docs inventory's parser of the client's settings registry, so a page or row that is renamed or
moved fails here instead of a check's link opening the wrong place.
"""
from __future__ import annotations

from urllib.parse import urlsplit

import pytest

from row_bot import status_checks
from row_bot.application import client_diagnosis
from scripts.docs.collect_inventory import collect_settings, collect_settings_controls

pytestmark = pytest.mark.contract


def _pages() -> dict[str, str]:
    return {page["id"]: page["title"] for page in collect_settings()}


def _target(href: str) -> tuple[str, str]:
    """(page id, row anchor) of a Settings link such as /settings/apps/github or /settings/knowledge#dream-cycle."""
    parts = urlsplit(href)
    assert parts.path.startswith("/settings/"), href
    return parts.path.removeprefix("/settings/").split("/")[0], parts.fragment


def test_every_settings_link_a_check_can_open_is_a_real_page_and_row():
    pages = _pages()
    rows = {(row["page_id"], row["anchor"]) for row in collect_settings_controls()}
    hrefs = {client_diagnosis.settings_href(check_id, "") for check_id in client_diagnosis._PLACES}
    hrefs |= {client_diagnosis.settings_href("", tab) for tab in client_diagnosis._PAGE_IDS}
    for href in sorted(href for href in hrefs if href):
        page, anchor = _target(href)
        assert page in pages, href
        if anchor:
            assert (page, anchor) in rows, href


def test_a_checks_page_name_is_the_name_settings_shows_it_under():
    pages = _pages()
    for tab in client_diagnosis._PAGE_IDS:
        page, _anchor = _target(client_diagnosis.settings_href("", tab) or "")
        assert pages[page] == tab, tab


def test_the_dream_cycle_check_opens_its_own_row_on_memory(monkeypatch):
    import row_bot.dream_cycle as dream_cycle

    monkeypatch.setattr(dream_cycle, "get_dream_status", lambda: {"enabled": False})
    result = status_checks.check_dream_cycle()

    assert result.settings_tab == "Memory & documents"
    assert client_diagnosis.settings_href("dream-cycle", result.settings_tab) == "/settings/knowledge#dream-cycle"
    rows = {(row["page_id"], row["anchor"]): row for row in collect_settings_controls()}
    assert rows[("knowledge", "dream-cycle")]["label"] == "Dream Cycle"
