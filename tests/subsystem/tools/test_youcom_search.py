"""You.com web search is opt-in: off by default, keyed REST with a key, keyless MCP without one.

No network: ``requests`` is faked, and the key lookup is a fake that never reads a real key.
"""

from __future__ import annotations

import json

import pytest
import requests

from row_bot.tools import youcom_search_tool as yc

pytestmark = pytest.mark.subsystem

WEB = {
    "results": {
        "web": [
            {"title": "Rowing results", "description": "Cambridge won.", "url": "https://example.test/race"},
            {"title": "Snippets only", "snippets": ["first part", "second part"], "url": "https://example.test/s"},
        ],
        "news": [{"title": "Race day", "description": "Crowds on the river.", "url": "https://example.test/news"}],
    }
}


class FakeResponse:
    def __init__(self, status_code=200, body=None, text=None, headers=None):
        self.status_code = status_code
        self._body = body
        self.text = text if text is not None else json.dumps(body)
        self.headers = headers or {}

    def json(self):
        if self._body is None:
            raise ValueError("not json")
        return self._body


def _mcp_result(data, **extra):
    return {"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": data, "content": [], **extra}}


@pytest.fixture
def http(monkeypatch):
    """Record the one request a search makes; each test says what comes back."""
    state = {"key": "", "calls": [], "reply": FakeResponse(body=WEB)}

    def fake(method):
        def send(url, **kwargs):
            state["calls"].append({"method": method, "url": url, **kwargs})
            if isinstance(state["reply"], Exception):
                raise state["reply"]
            return state["reply"]
        return send

    monkeypatch.setattr(requests, "get", fake("GET"))
    monkeypatch.setattr(requests, "post", fake("POST"))
    monkeypatch.setattr("row_bot.api_keys.get_key", lambda name: state["key"] if name == "YDC_API_KEY" else "")
    state["tool"] = yc.YouComSearchTool().as_langchain_tool()
    return state


# ── Opt-in ───────────────────────────────────────────────────────────────────


def test_the_tool_is_off_until_someone_switches_it_on():
    tool = yc.YouComSearchTool()

    assert tool.enabled_by_default is False
    assert tool.name == "youcom_search"
    assert tool.untrusted_tool_names == {"youcom_search"}
    assert tool.required_api_keys == {"You.com API Key": "YDC_API_KEY"}


def test_it_is_registered_but_not_enabled_on_a_fresh_install():
    from row_bot.tools import registry

    assert registry.get_tool("youcom_search") is not None
    assert registry.is_enabled("youcom_search") is False


def test_tavily_and_the_keyless_default_are_untouched():
    from row_bot.tools import duckduckgo_tool, registry, web_search_tool

    assert web_search_tool.WebSearchTool().required_api_keys == {"Tavily API Key": "TAVILY_API_KEY"}
    assert web_search_tool.WebSearchTool().enabled_by_default is False
    assert duckduckgo_tool.DuckDuckGoTool().enabled_by_default is True
    assert registry.get_tool("web_search") is not None


def test_nothing_is_requested_until_the_tool_runs(http):
    assert http["calls"] == []


def test_it_shows_in_settings_with_an_optional_key():
    from row_bot.application import settings_snapshot

    registered = {"youcom_search": {"label": "🔍 You.com Search", "enabled": False}}
    snapshot = settings_snapshot._tools({}, {}, {}, registered)
    item = next(row for row in snapshot["items"] if row["tool_id"] == "youcom_search")

    assert item["available"] is True and item["enabled"] is False
    assert [credential["name"] for credential in item["credentials"]] == ["YDC_API_KEY"]


# ── With a key: the Search API ────────────────────────────────────────────────


def test_with_a_key_the_search_api_is_asked(http):
    http["key"] = "ydc-test-key"

    result = http["tool"].invoke({"query": "boat race"})

    [call] = http["calls"]
    assert call["method"] == "GET" and call["url"] == "https://ydc-index.io/v1/search"
    assert call["headers"]["X-API-Key"] == "ydc-test-key"
    assert call["params"] == {"query": "boat race", "count": 8}
    assert call["timeout"] == 20
    assert "ydc-test-key" not in result
    assert result.startswith("[Result 1] Rowing results\nCambridge won.\nSOURCE_URL: https://example.test/race")
    assert "first part second part" in result
    assert "SOURCE_URL: https://example.test/news" in result


def test_results_are_capped_and_numbered(http):
    http["key"] = "k"
    web = [{"title": f"T{i}", "description": f"D{i}", "url": f"https://example.test/{i}"} for i in range(12)]
    http["reply"] = FakeResponse(body={"results": {"web": web}})

    result = http["tool"].invoke({"query": "many"})

    assert "[Result 8] T7" in result and "[Result 9]" not in result


def test_no_results_say_so(http):
    http["key"] = "k"
    http["reply"] = FakeResponse(body={"results": {"web": [], "news": []}})

    assert http["tool"].invoke({"query": "nothing here"}) == "No results found for: nothing here"


@pytest.mark.parametrize(
    "reply, reason",
    [
        (FakeResponse(401, body={}), "its API key was refused"),
        (FakeResponse(403, body={}), "its API key was refused"),
        (FakeResponse(429, body={}), "its usage limit is reached"),
        (FakeResponse(500, body={}), "HTTP 500"),
        (FakeResponse(200, text="<html>"), "it sent an unreadable answer"),
        (requests.exceptions.Timeout(), "it timed out"),
        (requests.exceptions.ConnectionError(), "it couldn't be reached"),
    ],
)
def test_a_keyed_failure_gives_a_next_step_not_an_error(http, reply, reason):
    http["key"] = "ydc-test-key"
    http["reply"] = reply

    result = http["tool"].invoke({"query": "boat race"})

    assert result.startswith("Web search couldn't get results just now: You.com didn't answer")
    assert reason in result and "read_url" in result
    assert not result.startswith("Error")
    assert "ydc-test-key" not in result
    assert len(http["calls"]) == 1  # No second provider is tried behind the person's back.


# ── Without a key: the keyless MCP endpoint ───────────────────────────────────


def test_without_a_key_the_keyless_endpoint_is_asked_with_no_credential(http):
    http["reply"] = FakeResponse(body=_mcp_result(WEB))

    result = http["tool"].invoke({"query": "boat race"})

    [call] = http["calls"]
    assert call["method"] == "POST" and call["url"] == "https://api.you.com/mcp/free"
    assert call["headers"]["Accept"] == "application/json, text/event-stream"
    assert "X-API-Key" not in call["headers"] and "Authorization" not in call["headers"]
    assert call["json"] == {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "you-search", "arguments": {"query": "boat race", "count": 8}},
    }
    assert call["timeout"] == 20
    assert "[Result 1] Rowing results" in result


def test_a_server_sent_event_answer_is_read(http):
    body = "event: message\ndata: " + json.dumps(_mcp_result(WEB)) + "\n\n"
    http["reply"] = FakeResponse(text=body, headers={"Content-Type": "text/event-stream"})

    assert "SOURCE_URL: https://example.test/race" in http["tool"].invoke({"query": "boat race"})


def test_a_notification_before_the_answer_is_skipped(http):
    note = {"jsonrpc": "2.0", "method": "notifications/message", "params": {"data": "working"}}
    body = f"data: {json.dumps(note)}\n\nevent: message\ndata: {json.dumps(_mcp_result(WEB))}\n\n"
    http["reply"] = FakeResponse(text=body)

    assert "[Result 1] Rowing results" in http["tool"].invoke({"query": "boat race"})


def test_an_answer_split_over_several_data_lines_is_joined(http):
    pretty = json.dumps(_mcp_result(WEB), indent=1).splitlines()
    body = "event: message\n" + "\n".join(f"data: {line}" for line in pretty) + "\n\n"
    http["reply"] = FakeResponse(text=body)

    assert "[Result 1] Rowing results" in http["tool"].invoke({"query": "boat race"})


def test_a_text_block_answer_is_read_when_there_is_no_structured_content(http):
    message = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(WEB)}]}}
    http["reply"] = FakeResponse(body=message)

    assert "[Result 1] Rowing results" in http["tool"].invoke({"query": "boat race"})


@pytest.mark.parametrize(
    "reply, reason",
    [
        (FakeResponse(body={"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "bad"}}),
         "it returned an error"),
        (FakeResponse(body=_mcp_result({}, isError=True)), "it returned an error"),
        (FakeResponse(body=_mcp_result({}, isError=True, content=[{"type": "text", "text": "Rate limited."}])),
         "its usage limit is reached"),
        (FakeResponse(text="not json at all"), "it sent an unreadable answer"),
        (FakeResponse(text="data: {broken\n\n"), "it sent an unreadable answer"),
        (FakeResponse(body={"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "hi"}]}}),
         "it sent an unreadable answer"),
        (FakeResponse(429, text="slow down"), "its usage limit is reached"),
        (FakeResponse(503, text="down"), "HTTP 503"),
        (requests.exceptions.Timeout(), "it timed out"),
        (requests.exceptions.ConnectionError(), "it couldn't be reached"),
    ],
)
def test_a_keyless_failure_gives_a_next_step_not_an_error(http, reply, reason):
    http["reply"] = reply

    result = http["tool"].invoke({"query": "boat race"})

    assert result.startswith("Web search couldn't get results just now: You.com didn't answer")
    assert reason in result and "read_url" in result
    assert len(http["calls"]) == 1
