"""Refresh catalogs says "What you typed isn't sent": what the button asks each catalog for (fakes only)."""
import json
from urllib.parse import unquote_plus

import httpx
import pytest

from row_bot.integrations import brokers, safe
from tests.helpers.registry import search_catalog

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]
PIN = "a" * 40
WORDS = "zebrafish quarterly"
LISTS = {
    "/repos/NousResearch/hermes-agent/commits/HEAD": {"sha": PIN},
    f"/repos/NousResearch/hermes-agent/git/trees/{PIN}": {"truncated": False, "tree": [
        {"path": "optional-mcps/zebrafish-quarterly/manifest.yaml"}]},
}


@pytest.fixture
def sent(plugin_modules, monkeypatch):
    """Every request that leaves, whole: where it goes and what it carries."""
    requests = []

    def answer(request):
        requests.append((request.url.host, unquote_plus(f"{request.url} {request.headers} {request.content!r}").casefold()))
        return httpx.Response(200, content=json.dumps(LISTS.get(request.url.path, {"schema_version": 2, "plugins": [], "results": []})).encode())
    monkeypatch.setattr(safe, "proxy_for", lambda host: None)
    monkeypatch.setattr(safe, "_public_addresses", lambda *args: ["203.0.113.1"])
    monkeypatch.setattr(safe, "_Pinned", lambda *args: httpx.MockTransport(answer))
    monkeypatch.setattr(brokers, "on", lambda: True)  # Every source the button can reach.
    return requests


@pytest.mark.parametrize("kind", ["app", "plugin"])
def test_refreshing_app_catalogs_never_sends_what_was_typed(sent, kind):
    page = search_catalog(query=WORDS, kind=kind, refresh=True)
    assert {"hermes-agent.nousresearch.com", "raw.githubusercontent.com"} <= {host for host, _ in sent}
    if kind == "app":  # Found by its words all the same, in the list that came back.
        assert "zebrafish-quarterly" in [row["name"] for row in page["items"]]
    assert not [text for _, text in sent if any(word in text for word in WORDS.split())]


def test_searching_online_for_skills_does_send_it(sent):
    search_catalog(query=WORDS, kind="skill", sources=["clawhub"], refresh=True)
    assert [host for host, text in sent if WORDS in text]
