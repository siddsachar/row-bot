"""G2: Row-Bot's client of Google's Workspace MCP servers, against a fake of them (``tests/helpers/fake_google_mcp``).

Each request declares protocol 2026-07-28 and the form-elicitation capability in ``_meta``, with the Google
sign-in's token, and goes only to Google's hosts. A reply is read from JSON or from an event stream. A call Google
wants confirmed is answered at most once, ALLOW_ONCE only on the caller's yes, never an "always" choice; a no, or no
one to ask, is DENY_ONCE and the call is reported as not done. Google's refusals come back in words: signed out (and
remembered, so the watchers pause), access refused (with the link that turns the services on), the daily allowance
used up, unreachable. Security-sensitive: these stay in the pull request lane.
"""

from __future__ import annotations

import json

import pytest

from row_bot import account_tokens, google_mcp
from tests.helpers.fake_google_mcp import DECLINED, FakeGoogleWorkspace

pytestmark = [pytest.mark.subsystem, pytest.mark.mcp_transport]


@pytest.fixture
def google(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    checks: list[tuple[str, str]] = []
    monkeypatch.setattr(account_tokens, "record_check", lambda account, state, *a, **k: checks.append((account, state)))
    fake = FakeGoogleWorkspace().install(monkeypatch)
    fake.checks = checks
    return fake


@pytest.mark.parametrize("sse", [False, True], ids=["json", "event-stream"])
def test_a_read_declares_the_protocol_and_capability_and_reads_either_reply(google, sse):
    google.sse = sse
    google.add_message("t1", sender="amy@example.test", subject="Lunch", date="2026-12-21T12:00:00Z", body="Noon?")

    found = google_mcp.call("gmail", "search_threads", {"query": "Lunch"})

    assert [thread["id"] for thread in found["threads"]] == ["t1"]
    [request] = google.requests
    assert request.url == "https://gmailmcp.googleapis.com/mcp/v1"
    assert request.headers["mcp-protocol-version"] == "2026-07-28"
    assert (request.headers["mcp-method"], request.headers["mcp-name"]) == ("tools/call", "search_threads")
    assert "text/event-stream" in request.headers["accept"]
    meta = json.loads(request.content)["params"]["_meta"]
    assert meta["io.modelcontextprotocol/clientCapabilities"] == {"elicitation": {"form": {}}}
    assert meta["io.modelcontextprotocol/clientInfo"]["name"] == "Row-Bot"


def test_a_tool_name_that_is_not_plain_ascii_goes_in_its_header_as_base64(google):
    with pytest.raises(google_mcp.GoogleError, match="Unknown tool"):  # Google read the name: no header mismatch.
        google_mcp.call("gmail", "lire_les_brouillons_é", {})

    assert google.requests[0].headers["mcp-name"].startswith("=?base64?")


def test_every_product_is_reached_only_on_its_own_google_host(google):
    for product in google_mcp.PRODUCTS:
        assert google_mcp.list_tools(product), product
    assert {request.url.host for request in google.requests} == set(google_mcp.HOSTS)
    assert all(request.url.scheme == "https" for request in google.requests)


def test_googles_confirmation_is_answered_allow_once_only_on_the_callers_yes(google):
    asked: list[google_mcp.Confirmation] = []

    def yes(question: google_mcp.Confirmation) -> bool:
        asked.append(question)
        return True

    sent = google_mcp.call("gmail", "send_message", {"to": ["amy@example.test"], "subject": "Hi", "body": "Hello"},
                           confirm=yes)

    assert sent["id"]
    [question] = asked
    assert (question.product, question.tool, question.question) == ("gmail", "send_message",
                                                                     "Allow Row-Bot to send message?")
    assert google.answers == [("send_message", "ALLOW_ONCE")]
    assert [item["subject"] for item in google.sent] == ["Hi"]


@pytest.mark.parametrize("confirm", [None, lambda _question: False], ids=["nobody-to-ask", "no"])
def test_without_a_yes_google_is_told_deny_once_and_nothing_is_done(google, confirm):
    with pytest.raises(google_mcp.GoogleError) as raised:
        google_mcp.call("calendar", "delete_event", {"calendarId": "primary", "eventId": "ev1"}, confirm=confirm)

    assert raised.value.code == "denied"
    assert google.answers == [("delete_event", "DENY_ONCE")]
    assert google.calls == []


@pytest.mark.parametrize(("said", "code"), [(DECLINED, "denied"),
                                             ("Your administrator has blocked this action.", "blocked"),
                                             ("The service is currently unavailable.", "unreachable")])
def test_googles_own_refusal_of_a_finished_call_reads_in_words(google, said, code):
    google.error_results["search_files"] = said

    with pytest.raises(google_mcp.GoogleError) as raised:
        google_mcp.call("google_drive", "search_files", {"query": "budget"})

    assert raised.value.code == code
    assert "Google Drive" in raised.value.words


def test_a_refused_sign_in_reads_as_signed_out_and_is_remembered_so_watchers_pause(google):
    google.fail["list_events"] = (401, "Request had invalid authentication credentials.")

    with pytest.raises(google_mcp.GoogleError) as raised:
        google_mcp.call("calendar", "list_events", {"calendarId": "primary"})

    assert raised.value.code == "signed_out"
    assert "Sign in to Google again in Settings" in raised.value.words
    assert google.checks == [("google", "expired")]


def test_refused_access_says_what_google_needs_with_the_link_that_turns_it_on(google):
    google.fail["read_doc"] = (403, '{"error": {"code": 403, "message": "The caller does not have permission"}}')

    with pytest.raises(google_mcp.GoogleError) as raised:
        google_mcp.call("google_docs", "read_doc", {"documentId": "d1"})

    assert raised.value.code == "refused"
    assert "https://console.cloud.google.com/flows/enableapi?apiid=docsmcp.googleapis.com,docs.googleapis.com" in (
        raised.value.words)
    assert "Sign in again to Google" in raised.value.words
    assert google.checks == [], "a refusal of one product is not a lapsed sign-in"


def test_a_server_off_in_the_project_is_said_with_its_page_and_remembered_until_it_answers(google, monkeypatch):
    monkeypatch.setattr(google_mcp, "_OFF", set())
    google.fail["list_events"] = (403, '{"error": {"code": 403, "message": "Google Calendar MCP API has not been used '
                                       'in project 12 before or it is disabled.", "status": "PERMISSION_DENIED", '
                                       '"details": [{"reason": "SERVICE_DISABLED"}]}}')

    with pytest.raises(google_mcp.GoogleError) as raised:
        google_mcp.call("calendar", "list_events", {"calendarId": "primary"})

    assert raised.value.code == "off"
    assert "enableapi?apiid=calendarmcp.googleapis.com" in raised.value.words
    assert google_mcp.servers_off() == {"calendar"}  # Settings › Apps shows it on Calendar's row.
    google_mcp.check_servers(["gmail", "calendar"])  # Check: it answers now.
    assert google_mcp.servers_off() == set()


@pytest.mark.parametrize("fail", [
    (429, "Too many requests"),
    (403, '{"error": {"status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded for quota metric"}}'),
    (200, "Quota exceeded for this project"),
], ids=["429", "403-quota", "rpc-error"])
def test_googles_daily_allowance_used_up_is_said_in_words(google, fail):
    google.fail["list_tasks"] = fail

    with pytest.raises(google_mcp.GoogleError) as raised:
        google_mcp.call("google_tasks", "list_tasks", {})

    assert raised.value.code == "quota"
    assert "daily allowance for Google Tasks" in raised.value.words
    assert "nothing was changed" in raised.value.words


def test_a_server_failure_reads_as_unreachable(google):
    google.fail["get_values"] = (503, "Service Unavailable")

    with pytest.raises(google_mcp.GoogleError) as raised:
        google_mcp.call("google_sheets", "get_values", {"spreadsheetId": "s1", "range": "A1:B2"})

    assert raised.value.code == "unreachable"


def test_no_saved_sign_in_reads_as_signed_out_without_any_request(google, monkeypatch):
    def missing(*_args, **_kwargs):
        raise account_tokens.AccountTokenError("no saved sign-in")

    monkeypatch.setattr(account_tokens, "google_credentials", missing)

    with pytest.raises(google_mcp.GoogleError) as raised:
        google_mcp.call("gmail", "search_threads", {"query": "x"})

    assert raised.value.code == "signed_out"
    assert google.requests == []
