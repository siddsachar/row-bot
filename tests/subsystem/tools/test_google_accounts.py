"""Several Google accounts (EC-G4): a default one, and others a chat names by their address.

The default account's sign-in stays where one Google sign-in always was, so one account works exactly as before and
an older Row-Bot still finds it; another account is added only when the person asks to add one; a call that names
none uses the default, a read may say all, a change never may; Google's tools grow an ``account`` argument only
while several accounts are connected. An in-memory keychain and a fake of Google's servers stand in: nothing
reaches Google.
"""
from __future__ import annotations

import json

import pytest

from row_bot import account_tokens, google_accounts, secret_store
from row_bot.tools import approval_gate
from row_bot.tools.calendar_tool import CalendarTool
from row_bot.tools.gmail_tool import GmailTool
from row_bot.tools.gmail_tool import approval_card as gmail_card
from row_bot.tools.google_workspace_tool import GoogleDriveTool
from tests.helpers.fake_google_mcp import FakeGoogleWorkspace
from tests.subsystem.plugins.conftest import MemoryKeyring

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


def _sign_in(subject: str, address: str, token: str = "") -> dict:
    return {"token": token or f"access-{subject}", "refresh_token": f"refresh-{subject}",
            "client_id": "fixture-client", "client_secret": "fixture-secret",
            "token_uri": "https://oauth2.googleapis.com/token", "scopes": list(account_tokens.GOOGLE_SCOPES),
            account_tokens.GOOGLE_ADDRESS: address, account_tokens.GOOGLE_SUBJECT: subject}


@pytest.fixture
def keychain(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "profile"))
    keyring = MemoryKeyring()
    secret_store._set_backend_for_tests(keyring)
    yield keyring
    secret_store._set_backend_for_tests(None)


# --- The store ---------------------------------------------------------------------------------------------------


def test_one_account_is_kept_exactly_where_one_google_sign_in_always_was(keychain):
    saved = google_accounts.save(_sign_in("111", "me@gmail.com"), add=False)

    assert saved.default and saved.slot == "google"
    assert account_tokens.read("google")["token"] == "access-111"  # An older Row-Bot reads it as it always did.
    assert [item.address for item in google_accounts.listed()] == ["me@gmail.com"]
    assert not google_accounts.several()
    assert google_accounts.resolve(None, read=True) == google_accounts.listed()


def test_adding_an_account_keeps_the_default_and_signing_in_again_replaces_only_its_own(keychain):
    google_accounts.save(_sign_in("111", "me@gmail.com"), add=False)
    added = google_accounts.save(_sign_in("222", "work@company.com"), add=True)

    assert not added.default
    assert [(item.address, item.default) for item in google_accounts.listed()] == [
        ("me@gmail.com", True), ("work@company.com", False)]
    assert account_tokens.read("google")["token"] == "access-111"

    # Signing in again to the work account (not adding) replaces the work account's sign-in, nothing else.
    google_accounts.save(_sign_in("222", "work@company.com", token="access-222-again"), add=False)
    assert account_tokens.read("google")["token"] == "access-111"
    assert account_tokens.read("google:222")["token"] == "access-222-again"
    assert len(google_accounts.listed()) == 2

    # Signing in again with another account without asking to add one replaces the default's, as it always did.
    google_accounts.save(_sign_in("333", "new@gmail.com"), add=False)
    assert [item.address for item in google_accounts.listed()] == ["new@gmail.com", "work@company.com"]


def test_a_call_names_its_account_by_address_and_only_a_read_may_say_all(keychain):
    google_accounts.save(_sign_in("111", "me@gmail.com"), add=False)
    google_accounts.save(_sign_in("222", "work@company.com"), add=True)

    assert [item.address for item in google_accounts.resolve("", read=False)] == ["me@gmail.com"]
    assert [item.address for item in google_accounts.resolve("WORK@company.com", read=False)] == ["work@company.com"]
    assert len(google_accounts.resolve("all", read=True)) == 2
    with pytest.raises(google_accounts.GoogleAccountChoice, match="A change goes to one Google account"):
        google_accounts.resolve("all", read=False)
    with pytest.raises(google_accounts.GoogleAccountChoice, match="me@gmail.com or work@company.com"):
        google_accounts.resolve("other@x.com", read=True)


def test_making_another_account_the_default_moves_its_sign_in_where_an_older_row_bot_reads_it(keychain):
    google_accounts.save(_sign_in("111", "me@gmail.com"), add=False)
    google_accounts.save(_sign_in("222", "work@company.com"), add=True)

    chosen = google_accounts.make_default("222")

    assert chosen.default and chosen.address == "work@company.com"
    assert account_tokens.read("google")["token"] == "access-222"
    assert account_tokens.read("google:111")["token"] == "access-111"
    assert account_tokens.read("google:222") is None
    assert [(item.address, item.default) for item in google_accounts.listed()] == [
        ("work@company.com", True), ("me@gmail.com", False)]


def test_disconnecting_one_account_leaves_the_others_and_the_next_becomes_the_default(keychain):
    google_accounts.save(_sign_in("111", "me@gmail.com"), add=False)
    google_accounts.save(_sign_in("222", "work@company.com"), add=True)
    google_accounts.save(_sign_in("333", "club@gmail.com"), add=True)

    assert google_accounts.remove("333").address == "club@gmail.com"
    assert account_tokens.read("google:333") is None
    assert google_accounts.remove(None).address == "me@gmail.com"  # The default: the next one takes its place.
    assert [(item.address, item.default) for item in google_accounts.listed()] == [("work@company.com", True)]
    assert account_tokens.read("google")["token"] == "access-222"

    google_accounts.remove(None)
    assert google_accounts.listed() == [] and account_tokens.read("google") is None


def test_an_older_sign_in_that_never_said_who_it_is_stays_the_default_and_is_named_plainly(keychain):
    older = _sign_in("", "")
    account_tokens.write("google", older)
    google_accounts.save(_sign_in("222", "work@company.com"), add=True)

    assert [item.label for item in google_accounts.listed()] == ["Google account", "work@company.com"]
    with pytest.raises(google_accounts.GoogleAccountChoice, match="Sign in to Google account again first"):
        google_accounts.make_default("222")


def test_row_bot_keeps_up_to_eight_google_accounts(keychain):
    google_accounts.save(_sign_in("100", "a0@x.com"), add=False)
    for number in range(1, google_accounts.MAX_ACCOUNTS):
        google_accounts.save(_sign_in(f"{100 + number}", f"a{number}@x.com"), add=True)
    with pytest.raises(google_accounts.GoogleAccountChoice, match="up to 8"):
        google_accounts.save(_sign_in("999", "one-more@x.com"), add=True)
    assert len(google_accounts.listed()) == google_accounts.MAX_ACCOUNTS


# --- The tools ---------------------------------------------------------------------------------------------------


def _tools(tool, monkeypatch) -> dict:
    monkeypatch.setattr(tool, "get_config", lambda key, default=None: default)
    return {item.name: item for item in tool.as_langchain_tools()}


def test_with_one_account_the_tools_say_exactly_what_they_always_did(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    FakeGoogleWorkspace().install(monkeypatch)

    for tool in (GmailTool(), CalendarTool(), GoogleDriveTool()):
        for item in _tools(tool, monkeypatch).values():
            assert "account" not in item.args, item.name  # Not a word more for the model with one account.


def test_with_several_accounts_a_read_uses_the_account_named_the_default_or_all_of_them(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    google = FakeGoogleWorkspace().install(monkeypatch, accounts=("me@gmail.com", "work@company.com"))
    google.add_message("t1", sender="ana@example.com", subject="Budget", date="2026-12-21T09:00:00Z")
    search = _tools(GmailTool(), monkeypatch)["search_gmail"]

    assert "me@gmail.com or work@company.com" in search.args["account"]["description"]
    search.invoke({"query": "budget", "account": "work@company.com"})
    search.invoke({"query": "budget"})
    assert google.slots == ["google:101", "google"]

    both = search.invoke({"query": "budget", "account": "all"})
    assert google.slots[2:] == ["google", "google:101"]
    assert both.index("== me@gmail.com ==") < both.index("== work@company.com ==")

    events = _tools(CalendarTool(), monkeypatch)["search_events"]
    events.invoke({"min_datetime": "2026-12-22 00:00:00", "max_datetime": "2026-12-22 23:59:00", "account": "all"})
    assert {"google", "google:101"} <= set(google.slots[4:])


def test_a_change_goes_to_one_account_and_its_card_says_which(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    google = FakeGoogleWorkspace().install(monkeypatch, accounts=("me@gmail.com", "work@company.com"))
    monkeypatch.setattr(approval_gate, "person_approval", lambda *a, **k: (True, ""))
    send = _tools(GmailTool(), monkeypatch)

    refused = json.loads(send["create_gmail_draft"].invoke(
        {"to": ["ana@example.com"], "subject": "Hi", "message": "Hello", "account": "all"}))
    assert refused["error"] == "account" and google.calls == []

    question, fields, _tells = gmail_card({"to": ["ana@example.com"], "subject": "Hi", "message": "Hello",
                                           "account": "work@company.com"})
    assert question == "Send this email?" and "From: work@company.com" in fields
    _question, fields, _tells = gmail_card({"to": ["ana@example.com"], "subject": "Hi", "message": "Hello"})
    assert "From: me@gmail.com" in fields  # The default, named while there are several.

    send["create_gmail_draft"].invoke({"to": ["ana@example.com"], "subject": "Hi", "message": "Hello",
                                       "account": "work@company.com"})
    assert google.slots == ["google:101"] and google.drafts


def test_with_one_account_a_card_names_no_account(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    FakeGoogleWorkspace().install(monkeypatch)

    _question, fields, _tells = gmail_card({"to": ["ana@example.com"], "subject": "Hi", "message": "Hello"})
    assert "From" not in fields
