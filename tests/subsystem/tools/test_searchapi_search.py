"""SearchApi web search is opt-in, needs a key, and passes on only words and addresses.

No network: SearchApi is a server on this computer's loopback, and the key lookup never reads a real key.
"""

from __future__ import annotations

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from row_bot import refused_keys
from row_bot.tools import searchapi_search_tool as sa

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

KEY = "searchapi-test-key"
IMAGE = "data:image/png;base64," + "A" * 4_000


def answer(rows=None, status="Success", **extra):
    body = {"search_metadata": {"status": status}, **extra}
    return body if rows is None else {**body, "organic_results": rows}


def reply(body=None, status=200, text=None, headers=None):
    return SimpleNamespace(status=status, text=json.dumps(body) if text is None else text, headers=headers or {})


ROW = {"position": 1, "title": "Rowing results", "snippet": "Cambridge won.", "link": "https://example.test/race",
       "domain": "example.test", "date": "Apr 4, 2026", "favicon": IMAGE, "thumbnail": IMAGE,
       "images": [IMAGE], "sitelinks": {"inline": [{"title": "More", "link": "https://example.test/more"}]}}


@pytest.fixture
def http(monkeypatch):
    """SearchApi on loopback: it records each request; each test says what comes back."""
    state = {"key": KEY, "saved": False, "calls": [], "reply": reply(answer([ROW]))}
    over = threading.Event()

    class SearchApi(BaseHTTPRequestHandler):
        def do_GET(self):
            parts = urlsplit(self.path)
            state["calls"].append({"path": parts.path, "params": parse_qs(parts.query),
                                   "headers": dict(self.headers.items())})
            said = state["reply"]
            if said is None:  # It never answers.
                over.wait(30)
                return
            if said == "hangs up":
                self.close_connection = True
                return
            data = said.text.encode()
            self.send_response(said.status)
            for name, value in said.headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), SearchApi)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    state["address"] = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(sa, "SEARCHAPI_URL", state["address"] + "/api/v1/search")
    monkeypatch.setattr(refused_keys, "_refused", {})
    monkeypatch.setattr("row_bot.api_keys.get_key", lambda name: state["key"] if name == sa.SEARCHAPI_KEY_ENV else "")
    monkeypatch.setattr("row_bot.api_keys.key_status", lambda name: {"configured": bool(state["key"] or state["saved"])})
    tool = sa.SearchApiSearchTool().as_langchain_tool()
    state["search"] = lambda query="boat race": tool.invoke({"query": query})
    yield state
    over.set()
    server.shutdown()
    server.server_close()


def test_it_is_registered_off_and_its_results_are_untrusted():
    from row_bot.tools import registry

    tool = registry.get_tool("searchapi_search")
    assert tool is not None and tool.enabled_by_default is False
    assert registry.is_enabled("searchapi_search") is False
    assert tool.untrusted_tool_names == {"searchapi_search"}
    assert tool.required_api_keys == {"SearchApi API Key": "SEARCHAPI_API_KEY"}


def test_settings_show_it_with_a_key_it_needs():
    from row_bot.application import settings_snapshot

    registered = {"searchapi_search": {"label": "🔍 SearchApi Search", "enabled": False}}
    snapshot = settings_snapshot._tools({}, {}, {}, registered)
    item = next(row for row in snapshot["items"] if row["tool_id"] == "searchapi_search")

    assert item["available"] is True and item["enabled"] is False
    [key] = item["credentials"]
    assert (key["name"], key["optional"]) == ("SEARCHAPI_API_KEY", False)


def test_the_request_carries_the_key_in_a_header_only(http):
    result = http["search"]()

    [call] = http["calls"]
    assert call["path"] == "/api/v1/search"
    assert call["params"] == {"engine": ["google"], "q": ["boat race"]}
    assert call["headers"]["Authorization"] == f"Bearer {KEY}"
    assert KEY not in result


def test_only_words_and_the_address_reach_the_model(http):
    """The rows carry inline images and nested links; none of it is passed on."""
    assert http["search"]() == (
        "[Result 1] Rowing results\nApr 4, 2026: Cambridge won.\nSOURCE_URL: https://example.test/race")


def test_a_google_redirect_names_its_site_and_an_untitled_row_keeps_its_address(http):
    link = "https://www.google.com/goto?url=abc"
    http["reply"] = reply(answer([
        {"title": "Race", "snippet": "one\ntwo", "link": link, "link_token": "t", "domain": "example.test"},
        {"link": "https://example.test/only-a-link"}, {"title": "No link"}, {"title": "Bad", "link": "javascript:x"},
        "not a row"]))

    assert http["search"]() == (
        f"[Result 1] Race (example.test)\none two\nSOURCE_URL: {link}\n\n---\n\n"
        "[Result 2] https://example.test/only-a-link\n\nSOURCE_URL: https://example.test/only-a-link")


def test_results_are_capped(http):
    http["reply"] = reply(answer([{**ROW, "link": f"https://example.test/{n}"} for n in range(20)]))

    assert http["search"]().count("SOURCE_URL:") == sa._MAX_RESULTS


@pytest.mark.parametrize("body", [answer(), answer([]), answer(error="Google didn't return any results.")])
def test_no_results_say_so(http, body):
    http["reply"] = reply(body)

    assert http["search"]() == "No results found for: boat race"


@pytest.mark.parametrize(("said", "reason"), [
    (reply({"error": "secret words"}, status=429), "its usage limit is reached"),
    (reply({"error": "secret words"}, status=500), "HTTP 500"),
    (reply(answer(error="secret words")), "it returned an error"),
    (reply(answer([ROW], status="Processing")), "the search didn't finish"),
    (reply(answer([{"title": "No link"}])), "it sent an unreadable answer"),
    (reply(answer({"0": ROW})), "it sent an unreadable answer"),
    (reply(answer({})), "it sent an unreadable answer"),
    (reply(["secret words"]), "it sent an unreadable answer"),
    (reply(text="<html>secret words"), "it sent an unreadable answer"),
])
def test_a_failure_gives_a_next_step_and_never_the_answers_own_words(http, said, reason):
    http["reply"] = said

    result = http["search"]()
    assert result == sa.SEARCH_FAILED.format(reason=reason)
    assert "secret words" not in result


def test_a_redirect_is_not_followed_so_the_key_stays_put(http):
    http["reply"] = reply({}, status=302, headers={"Location": http["address"] + "/elsewhere"})

    assert "HTTP 302" in http["search"]()
    assert len(http["calls"]) == 1


def test_a_service_that_cant_be_reached_or_is_too_slow_says_so(http, monkeypatch):
    # A connection that is dropped, not a closed port: Windows takes about 2 seconds to refuse one.
    http["reply"] = "hangs up"
    assert "it couldn't be reached" in http["search"]()

    http["reply"] = None
    monkeypatch.setattr(sa, "_TIMEOUT_SECONDS", 0.2)
    assert "it timed out" in http["search"]()


def test_a_too_long_answer_is_cut_off(http, monkeypatch):
    monkeypatch.setattr(sa, "_MAX_BYTES", 1_000)

    assert "its answer was too long" in http["search"]()


def test_a_refused_key_is_the_persons_to_fix(http, caplog):
    http["reply"] = reply({"error": "Invalid API key."}, status=401)

    with caplog.at_level(logging.DEBUG):
        result = http["search"]()
    assert result == sa.KEY_FAILED.format(reason="it refused the saved key")
    assert KEY not in result + caplog.text


def test_settings_say_the_key_was_refused_until_searchapi_takes_it(http, monkeypatch):
    from row_bot.application import settings_snapshot
    from row_bot.secret_store import fingerprint

    def refused(saved: str = KEY) -> set[str]:
        monkeypatch.setattr(settings_snapshot, "_credential_status", lambda _name: {
            "configured": True, "source": "keyring", "fingerprint": fingerprint(saved)})
        return {row["tool_id"] for row in settings_snapshot._tools({}, {}, {}, {})["items"]
                for key in row["credentials"] if key["refused"]}

    assert refused() == set()
    http["reply"] = reply({"error": "Invalid API key."}, status=401)
    http["search"]()
    assert refused() == {"searchapi_search"}
    assert refused("another-key-9876") == set()
    http["reply"] = reply({}, status=500)  # Not an answer about the key.
    http["search"]()
    assert refused() == {"searchapi_search"}
    http["reply"] = reply(answer([ROW]))
    http["search"]()
    assert refused() == set()


@pytest.mark.parametrize(("key", "saved", "reason"), [
    ("", False, "it has no saved key"),
    ("", True, "its saved key can't be read from this computer's key store"),
    ("two\nlines", True, "the saved text isn't a key"),
    ("clé", True, "the saved text isn't a key"),
])
def test_without_a_usable_key_nothing_is_sent(http, key, saved, reason):
    http.update(key=key, saved=saved)

    assert http["search"]() == sa.KEY_FAILED.format(reason=reason)
    assert http["calls"] == []


def test_stop_ends_the_request(http):
    from row_bot.cancellation import CancellationScope, use_cancellation_scope

    http["reply"] = None
    scope = CancellationScope()
    timer = threading.Timer(0.3, scope.cancel)
    timer.start()
    with use_cancellation_scope(scope):
        assert http["search"]() == "The web search was stopped."
    timer.join()


def test_a_switched_off_searchapi_isnt_brought_up_in_a_chat():
    import row_bot.agent as agent

    off = next(field.text for field in agent._runtime_turn_fields(["row_bot_status"]) if field.key == "tools_off")

    assert "web_search" in off and "SearchApi" not in off


def test_a_searchapi_app_is_noted_as_an_overlap_with_web_search():
    from row_bot.mcp_client.conflicts import overlap_note

    assert overlap_note("searchapi", {}) == "Row-Bot also has its own Web Search tools."


def test_row_bot_asks_before_turning_it_on_and_says_where_searches_go():
    from row_bot import self_settings

    name, label, _ = self_settings.resolve_tool_name("SearchApi search")
    change = self_settings.tool_change(name, label, True)

    assert name == "searchapi_search" and change.tier == "capability"
    assert "Web searches then go to SearchApi, with your SearchApi key. Without a saved key they fail." in change.description
