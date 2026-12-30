"""Opt-in live check of Google's Workspace MCP servers through Row-Bot (G2), after a person signed in to Google in
the Row-Bot UI. The sign-in stays in their keychain: this test never sees, asks for or prints a token, and it only
reads (Gmail's newest thread, the calendar list, each allowed product's tool list). Nothing here writes to Google,
and no mail or event content is printed: the checks are on shape only.

Run it against the data folder of the Row-Bot that was used to sign in (never your everyday one). The suite gives
every test its own data folder, so the live one is named separately (``ROW_BOT_GOOGLE_LIVE_DATA``) and Row-Bot's
modules are re-bound to it. ``ROW_BOT_TEST_MODE=0`` lets Row-Bot read that sign-in's keychain entry::

    ROW_BOT_TEST_MODE=0 ROW_BOT_GOOGLE_LIVE_DATA=<that folder> ROW_BOT_GOOGLE_LIVE=1 uv run python -m pytest tests/e2e/test_google_workspace_live.py
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.live_provider]


@pytest.fixture
def data_dir(reload_for_data_dir) -> Path:
    folder = os.environ.get("ROW_BOT_GOOGLE_LIVE_DATA", "")
    if os.environ.get("ROW_BOT_GOOGLE_LIVE") != "1" or not folder or os.environ.get("ROW_BOT_TEST_MODE") != "0":
        pytest.skip("set ROW_BOT_GOOGLE_LIVE=1, ROW_BOT_TEST_MODE=0 and ROW_BOT_GOOGLE_LIVE_DATA to a live-validation "
                    "data folder")
    path = Path(folder).resolve()
    everyday = [(Path.home() / name).resolve() for name in (".row-bot", ".thoth")]
    if any(path == root or path.is_relative_to(root) for root in everyday):
        pytest.fail("never point the live check at your everyday Row-Bot data folder")
    # The keychain entry's service name is bound to the folder.
    reload_for_data_dir(path, "row_bot.secret_store", "row_bot.account_tokens", "row_bot.google_mcp")
    return path


def test_a_real_gmail_read_through_googles_gmail_server(data_dir):
    from row_bot import account_tokens, google_mcp

    assert "gmail" in account_tokens.google_granted(), "sign in to Google in Row-Bot with Gmail allowed first"
    found = google_mcp.call("gmail", "search_threads", {"query": "in:inbox", "pageSize": 1})
    assert isinstance(found, dict)
    for thread in found.get("threads") or []:
        assert thread.get("id") and isinstance(thread.get("messages"), list)


def test_every_allowed_product_answers_and_the_calendar_list_reads(data_dir):
    from row_bot import account_tokens, google_mcp

    allowed = google_mcp.chosen(account_tokens.google_granted())
    assert allowed, "sign in to Google in Row-Bot first"
    for product in allowed:
        assert google_mcp.list_tools(product), f"{product} listed no tools"
    if "calendar" in allowed:
        calendars = google_mcp.call("calendar", "list_calendars", {})
        assert isinstance(calendars, dict) and isinstance(calendars.get("calendars"), list)
