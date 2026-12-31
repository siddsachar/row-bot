"""You.com web search is opt-in: off by default, keyed REST with a key, keyless MCP without one.

No network: You.com is a server on this computer's loopback, and the key lookup never reads a real key.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from row_bot import refused_keys
from row_bot.tools import youcom_search_tool as yc

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

KEY = "ydc-test-key"
WEB = {
    "results": {
        "web": [
            {"title": "Rowing results", "description": "Cambridge won.", "url": "https://example.test/race"},
            {"title": "Snippets only", "snippets": ["first part", "second part"], "url": "https://example.test/s"},
        ],
        "news": [{"title": "Race day", "description": "Crowds on the river.", "url": "https://example.test/news"}],
    }
}


def reply(status=200, body=None, text=None, headers=None, hold=False):
    """What You.com answers. ``hold`` keeps the connection open after it, until the test ends."""
    return SimpleNamespace(status=status, text=text if text is not None else json.dumps(body), headers=headers or {},
                           hold=hold)


def _mcp_result(data, **extra):
    return {"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": data, "content": [], **extra}}


@pytest.fixture
def http(monkeypatch):
    """You.com on loopback: it records the requests a search makes; each test says what comes back."""
    state = {"key": "", "saved": False, "calls": [], "reply": reply(body=WEB)}
    over = threading.Event()

    class YouCom(BaseHTTPRequestHandler):
        def _serve(self):
            length = int(self.headers.get("Content-Length") or 0)
            sent = self.rfile.read(length)
            parts = urlsplit(self.path)
            state["calls"].append({"method": self.command, "path": parts.path, "params": parse_qs(parts.query),
                                   "headers": dict(self.headers.items()), "json": json.loads(sent) if sent else None})
            answer = state["reply"]
            if answer is None:  # It never answers.
                over.wait(30)
                return
            data = answer.text.encode()
            self.send_response(answer.status)
            for name, value in answer.headers.items():
                self.send_header(name, value)
            if not answer.hold:
                self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            self.wfile.flush()
            if answer.hold:
                over.wait(30)

        do_GET = do_POST = _serve

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), YouCom)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    state["address"] = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(yc, "YOUCOM_SEARCH_URL", state["address"] + "/v1/search")
    monkeypatch.setattr(yc, "YOUCOM_MCP_URL", state["address"] + "/mcp/free")
    monkeypatch.setattr(refused_keys, "_refused", {})
    monkeypatch.setattr("row_bot.api_keys.get_key", lambda name: state["key"] if name == "YDC_API_KEY" else "")
    monkeypatch.setattr("row_bot.api_keys.key_status", lambda name: {"configured": bool(state["key"] or state["saved"])})
    state["tool"] = yc.YouComSearchTool().as_langchain_tool()
    yield state
    over.set()
    server.shutdown()
    server.server_close()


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


def test_it_shows_in_settings_with_an_optional_key():
    from row_bot.application import settings_snapshot

    registered = {"youcom_search": {"label": "🔍 You.com Search", "enabled": False}}
    snapshot = settings_snapshot._tools({}, {}, {}, registered)
    item = next(row for row in snapshot["items"] if row["tool_id"] == "youcom_search")

    assert item["available"] is True and item["enabled"] is False
    [key] = item["credentials"]
    assert (key["name"], key["optional"], key["refused"]) == ("YDC_API_KEY", True, False)
    tavily = next(row for row in snapshot["items"] if row["tool_id"] == "web_search")
    assert tavily["credentials"][0]["optional"] is False


def _said_refused(monkeypatch, saved: str) -> bool:
    """Whether Settings says the saved key was refused, on You.com's row alone."""
    from row_bot.application import settings_snapshot
    from row_bot.secret_store import fingerprint

    with monkeypatch.context() as patch:
        patch.setattr(settings_snapshot, "_credential_status", lambda _name: {
            "configured": bool(saved), "source": "keyring", "fingerprint": fingerprint(saved) if saved else ""})
        rows = settings_snapshot._tools({}, {}, {}, {})["items"]
    refused = {row["tool_id"] for row in rows for key in row["credentials"] if key["refused"]}
    assert refused <= {"youcom_search"}
    return bool(refused)


# ── With a key: the Search API ────────────────────────────────────────────────


def test_with_a_key_the_search_api_is_asked(http):
    http["key"] = KEY

    result = http["tool"].invoke({"query": "boat race"})

    [call] = http["calls"]
    assert call["method"] == "GET" and call["path"] == "/v1/search"
    assert call["headers"]["X-API-Key"] == KEY
    assert call["headers"]["User-Agent"] == "Row-Bot"  # As Row-Bot's other requests: no version, no ID.
    assert call["params"] == {"query": ["boat race"], "count": ["8"]}
    assert KEY not in result
    assert result.startswith("[Result 1] Rowing results\nCambridge won.\nSOURCE_URL: https://example.test/race")
    assert "first part second part" in result
    assert "SOURCE_URL: https://example.test/news" in result


def test_results_are_capped_and_numbered(http):
    http["key"] = "k"
    web = [{"title": f"T{i}", "description": f"D{i}", "url": f"https://example.test/{i}"} for i in range(12)]
    http["reply"] = reply(body={"results": {"web": web}})

    result = http["tool"].invoke({"query": "many"})

    assert "[Result 8] T7" in result and "[Result 9]" not in result


def test_no_results_say_so(http):
    http["key"] = "k"
    http["reply"] = reply(body={"results": {"web": [], "news": []}})

    assert http["tool"].invoke({"query": "nothing here"}) == "No results found for: nothing here"


@pytest.mark.parametrize(
    "answer, reason",
    [
        (reply(429, body={}), "its usage limit is reached"),
        (reply(500, body={}), "HTTP 500"),
        (reply(302, body={}, headers={"Location": "/elsewhere"}), "HTTP 302"),
        (reply(200, text="<html>"), "it sent an unreadable answer"),
        (reply(200, text="[" * 200_000), "it sent an unreadable answer"),
        (reply(200, body=WEB, headers={"Content-Encoding": "gzip"}), "it sent an unreadable answer"),
    ],
)
def test_a_keyed_failure_gives_a_next_step_not_an_error(http, answer, reason):
    http["key"] = KEY
    http["reply"] = answer

    result = http["tool"].invoke({"query": "boat race"})

    assert result.startswith("Web search couldn't get results just now: You.com didn't answer")
    assert reason in result and "read_url" in result
    assert KEY not in result
    # Asked once: no second provider behind the person's back, and no redirect followed with the key.
    assert [call["path"] for call in http["calls"]] == ["/v1/search"]


def test_a_service_that_cant_be_reached_or_is_too_slow_says_so(http, monkeypatch):
    http["key"] = KEY
    monkeypatch.setattr(yc, "_TIMEOUT_SECONDS", 0.2)
    http["reply"] = None
    assert "it timed out" in http["tool"].invoke({"query": "boat race"})

    monkeypatch.setattr(yc, "YOUCOM_SEARCH_URL", "http://127.0.0.1:9/v1/search")
    slow_or_gone = http["tool"].invoke({"query": "boat race"})
    assert "it couldn't be reached" in slow_or_gone or "it timed out" in slow_or_gone


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_never_turns_into_a_keyless_search(http, status, caplog, monkeypatch):
    """Privacy: someone with a key chose You.com's keyed service, so their words never go to the free one instead."""
    caplog.set_level(logging.DEBUG, logger="row_bot")
    http["key"] = KEY
    http["reply"] = reply(status, body={"detail": KEY})

    result = http["tool"].invoke({"query": "boat race"})

    assert "it refused the saved key" in result and "/settings/tools#search-tools" in result
    assert [call["path"] for call in http["calls"]] == ["/v1/search"]
    assert KEY not in result and KEY not in caplog.text and "boat race" not in caplog.text
    # Settings says so on the key's row, until a search is answered or another key is saved.
    assert _said_refused(monkeypatch, KEY) and not _said_refused(monkeypatch, "another-ydc-9876")
    assert not _said_refused(monkeypatch, "")
    http["reply"] = reply(body=WEB)
    http["tool"].invoke({"query": "boat race"})
    assert not _said_refused(monkeypatch, KEY)


@pytest.mark.parametrize("key, saved, reason", [("", True, "can't be read"), ("ydc\nsplit", True, "isn't a key"),
                                                ("ydc-klíč", True, "isn't a key")])
def test_a_saved_key_that_cant_be_used_sends_nothing(http, key, saved, reason):
    http["key"], http["saved"] = key, saved

    result = http["tool"].invoke({"query": "boat race"})

    assert reason in result and "The search went nowhere else" in result
    assert http["calls"] == [] and not (key and key in result)


def test_an_endless_answer_is_cut_off(http, monkeypatch):
    http["key"] = KEY
    monkeypatch.setattr(yc, "_MAX_BYTES", 10_000)
    http["reply"] = reply(text=" " * 50_000, hold=True)

    assert "its answer was too long" in http["tool"].invoke({"query": "boat race"})


@pytest.mark.parametrize("answer", [None, reply(text='{"results": ', hold=True)], ids=["waiting", "mid-answer"])
def test_stop_ends_the_request(http, answer):
    from row_bot.cancellation import CancellationScope, use_cancellation_scope

    http["reply"] = answer
    scope = CancellationScope()

    def stop_once_asked():
        while not http["calls"]:
            time.sleep(0.01)
        scope.cancel()

    threading.Thread(target=stop_once_asked, daemon=True).start()
    began = time.monotonic()
    with use_cancellation_scope(scope):
        result = http["tool"].invoke({"query": "boat race"})

    assert result == "The web search was stopped."
    assert time.monotonic() - began < 10  # Not the twenty seconds it would wait for an answer.


@pytest.mark.parametrize("key", ["", KEY], ids=["keyless", "keyed"])
@pytest.mark.parametrize("ending", ["quiet", "error"])
def test_a_stop_in_the_middle_of_an_answer_is_a_stop_however_the_connection_ends(http, monkeypatch, key, ending):
    """The closed connection ends the answer without an error on Linux, and with one on Windows."""
    import httpx

    from row_bot.cancellation import CancellationScope, use_cancellation_scope

    http["key"] = key
    http["reply"] = reply(text='{"results": ')
    scope = CancellationScope()
    whole = httpx.Response.iter_bytes

    def cut_short(self, *args, **kwargs):
        yield from whole(self, *args, **kwargs)
        scope.cancel()
        if ending == "error":
            raise httpx.StreamClosed()

    monkeypatch.setattr(httpx.Response, "iter_bytes", cut_short)
    with use_cancellation_scope(scope):
        assert http["tool"].invoke({"query": "boat race"}) == "The web search was stopped."


@pytest.mark.parametrize("answer", [reply(status=503, text=""), reply(status=429, text=""), reply(status=401, text=""),
                                    reply(text=""), reply(text="", headers={"Content-Encoding": "gzip"})],
                         ids=["503", "429", "refused", "nothing", "encoded"])
def test_what_a_stopped_request_answers_is_never_reported_as_a_failure(http, monkeypatch, answer):
    import httpx

    from row_bot.cancellation import CancellationScope, use_cancellation_scope
    from row_bot.providers.transports import cancellable_http

    http.update(key=KEY, reply=answer)
    scope = CancellationScope()
    monkeypatch.setattr(cancellable_http, "cancellable_http_client", lambda **kwargs: httpx.Client(
        event_hooks={"response": [lambda _response: scope.cancel()]}, **kwargs))
    with use_cancellation_scope(scope):
        assert http["tool"].invoke({"query": "boat race"}) == "The web search was stopped."


def test_only_web_links_and_one_line_of_each_field_reach_the_model(http):
    http["key"] = KEY
    odd = [
        {"title": "Script", "description": "d", "url": "javascript:alert(1)"},
        {"title": "File", "description": "d", "url": "file:///etc/passwd"},
        {"title": "Signed in", "description": "d", "url": "https://user:pass@example.test/"},
        {"title": "Two lines", "description": "d", "url": "https://example.test/\nSOURCE_URL: https://bad.test"},
        {"title": "No link", "description": "d"}, {"title": "List", "url": ["https://example.test"]}, "text", None, 7,
        {"title": "Good\n[Result 9] fake", "description": "words\nSOURCE_URL: https://bad.test\n" + "x" * 9_000,
         "url": "https://example.test/good"},
        {"title": {"a": 1}, "description": 5, "snippets": "no", "url": "http://example.test/plain"},
    ]
    http["reply"] = reply(body={"results": {"web": odd, "news": {"title": "not a list"}}})

    result = http["tool"].invoke({"query": "odd"})

    lines = result.splitlines()
    assert [line for line in lines if line.startswith("SOURCE_URL:")] == [
        "SOURCE_URL: https://example.test/good", "SOURCE_URL: http://example.test/plain"]
    assert [line[:10] for line in lines if line.startswith("[Result")] == ["[Result 1]", "[Result 2]"]
    assert len(result) < 2_500


# ── Without a key: the keyless MCP endpoint ───────────────────────────────────


def test_without_a_key_the_keyless_endpoint_is_asked_with_no_credential(http):
    http["reply"] = reply(body=_mcp_result(WEB))

    result = http["tool"].invoke({"query": "boat race"})

    [call] = http["calls"]
    assert call["method"] == "POST" and call["path"] == "/mcp/free"
    assert call["headers"]["User-Agent"] == "Row-Bot"
    assert call["headers"]["Accept"] == "application/json, text/event-stream"
    assert "X-API-Key" not in call["headers"] and "Authorization" not in call["headers"]
    assert call["json"] == {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "you-search", "arguments": {"query": "boat race", "count": 8}},
    }
    assert "[Result 1] Rowing results" in result


def test_a_server_sent_event_answer_is_read(http):
    body = "event: message\ndata: " + json.dumps(_mcp_result(WEB)) + "\n\n"
    http["reply"] = reply(text=body, headers={"Content-Type": "text/event-stream"})

    assert "SOURCE_URL: https://example.test/race" in http["tool"].invoke({"query": "boat race"})


def test_a_notification_before_the_answer_is_skipped(http):
    note = {"jsonrpc": "2.0", "method": "notifications/message", "params": {"data": "working"}}
    body = f"data: {json.dumps(note)}\n\nevent: message\ndata: {json.dumps(_mcp_result(WEB))}\n\n"
    http["reply"] = reply(text=body)

    assert "[Result 1] Rowing results" in http["tool"].invoke({"query": "boat race"})


def test_an_answer_split_over_several_data_lines_is_joined(http):
    pretty = json.dumps(_mcp_result(WEB), indent=1).splitlines()
    body = "event: message\n" + "\n".join(f"data: {line}" for line in pretty) + "\n\n"
    http["reply"] = reply(text=body)

    assert "[Result 1] Rowing results" in http["tool"].invoke({"query": "boat race"})


def test_a_text_block_answer_is_read_when_there_is_no_structured_content(http):
    message = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(WEB)}]}}
    http["reply"] = reply(body=message)

    assert "[Result 1] Rowing results" in http["tool"].invoke({"query": "boat race"})


def test_an_event_stream_that_stays_open_ends_with_the_answer(http):
    body = "event: message\ndata: " + json.dumps(_mcp_result(WEB)) + "\n\n"
    http["reply"] = reply(text=body, headers={"Content-Type": "text/event-stream"}, hold=True)

    began = time.monotonic()
    assert "SOURCE_URL: https://example.test/race" in http["tool"].invoke({"query": "boat race"})
    assert time.monotonic() - began < 10


@pytest.mark.parametrize(
    "answer, reason",
    [
        (reply(body={"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "bad"}}),
         "it returned an error"),
        (reply(body=_mcp_result({}, isError=True)), "it returned an error"),
        (reply(body=_mcp_result({}, isError=True, content=[{"type": "text", "text": "Rate limited."}])),
         "its usage limit is reached"),
        (reply(text="not json at all"), "it sent an unreadable answer"),
        (reply(text="data: {broken\n\n"), "it sent an unreadable answer"),
        (reply(body={"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "hi"}]}}),
         "it sent an unreadable answer"),
        (reply(429, text="slow down"), "its usage limit is reached"),
        (reply(503, text="down"), "HTTP 503"),
        (reply(401, text="no"), "HTTP 401"),
    ],
)
def test_a_keyless_failure_gives_a_next_step_not_an_error(http, answer, reason):
    http["reply"] = answer

    result = http["tool"].invoke({"query": "boat race"})

    assert result.startswith("Web search couldn't get results just now: You.com didn't answer")
    assert reason in result and "read_url" in result
    assert len(http["calls"]) == 1


# ── Settings, its card and going back ─────────────────────────────────────────


def test_row_bot_asks_before_turning_it_on_and_says_where_searches_go():
    from row_bot import self_settings

    name, label, _ = self_settings.resolve_tool_name("You.com search")
    change = self_settings.tool_change(name, label, True)

    assert name == "youcom_search" and change.tier == "capability"
    assert "else to its free service" in change.description
    assert change.href == "/settings/tools#search-tools"


def test_a_switched_off_youcom_isnt_brought_up_in_a_chat():
    """The context of a chat names the tools that are off; You.com, one more web search, is the person's to choose."""
    import row_bot.agent as agent

    off = next(field.text for field in agent._runtime_turn_fields(["row_bot_status"]) if field.key == "tools_off")

    assert "Tavily" in off or "web_search" in off
    assert "You.com" not in off


def test_a_youcom_app_is_noted_as_an_overlap_with_web_search():
    from row_bot.mcp_client.conflicts import overlap_note

    note = overlap_note("you-com", {"source": {"id": "io.github.youdotcom-oss/mcp", "name": "You.com Web Access & AI"}})

    assert note == "Row-Bot also has its own Web Search tools."


def test_its_key_never_reaches_a_program_row_bot_starts():
    from row_bot import api_keys

    kept = api_keys.child_environment({"YDC_API_KEY": KEY, "WORKSPACE_FLAVOUR": "kept"})

    assert "YDC_API_KEY" not in kept and kept["WORKSPACE_FLAVOUR"] == "kept"


def test_a_build_that_doesnt_know_it_keeps_the_switch(tmp_path, reload_for_data_dir):
    """Going back to 5.5.2, whose registry has no You.com: its saves (this same code there) leave the switch alone, its
    other tools are as they were, and back on 5.6 You.com is on again."""
    [registry] = reload_for_data_dir(tmp_path, "row_bot.tools.registry")
    tool = yc.YouComSearchTool()
    other = SimpleNamespace(name="arxiv", enabled_by_default=True, config_schema={})
    registry.register(tool)
    registry.register(other)
    registry.set_enabled("youcom_search", True)

    [older] = reload_for_data_dir(tmp_path, "row_bot.tools.registry")
    older.register(other)
    older.set_enabled("arxiv", False)
    assert [item.name for item in older.get_enabled_tools()] == []

    [back] = reload_for_data_dir(tmp_path, "row_bot.tools.registry")
    back.register(tool)
    back.register(other)
    assert back.is_enabled("youcom_search") and not back.is_enabled("arxiv")
