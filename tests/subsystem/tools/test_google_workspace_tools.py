"""Google Drive, Docs, Sheets and Tasks as Row-Bot tools over Google's MCP servers (G2), against a fake of them.

A product's tools are offered only while Google's sign-in allows it; sharing, the bin and deleting are off until
the person ticks them, and every change asks first; what the model gives is sent in Google's own argument shapes.
"""

from __future__ import annotations

import json

import pytest

from row_bot.tools import approval_gate
from row_bot.tools.google_workspace_tool import GoogleDocsTool, GoogleDriveTool, GoogleSheetsTool, GoogleTasksTool
from tests.helpers.fake_google_mcp import FakeGoogleWorkspace

pytestmark = pytest.mark.subsystem


@pytest.fixture
def google(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    return FakeGoogleWorkspace().install(monkeypatch)


def _tools(tool, monkeypatch, selected=None) -> dict:
    if selected is not None:
        monkeypatch.setattr(tool, "get_config", lambda key, default=None: selected)
    return {item.name: item for item in tool.as_langchain_tools()}


def test_risky_actions_start_off_and_every_change_asks(google, monkeypatch):
    drive, tasks = GoogleDriveTool(), GoogleTasksTool()

    assert set(_tools(drive, monkeypatch)) == {"drive_search_files", "drive_read_file", "drive_create_file"}
    assert set(_tools(tasks, monkeypatch)) == {"tasks_list", "tasks_list_lists", "tasks_create", "tasks_complete"}
    assert drive.destructive_tool_names == {"drive_create_file", "drive_share_file", "drive_trash_file"}
    assert GoogleDocsTool().destructive_tool_names == {"docs_append_text", "docs_replace_text"}
    # Everything read from Google is outside content: memory never takes facts from the answer it feeds.
    assert GoogleSheetsTool().untrusted_tool_names == {"sheets_get_values"}
    assert tasks.untrusted_tool_names == {"tasks_list", "tasks_list_lists"}
    assert drive.untrusted_tool_names == {"drive_search_files", "drive_read_file"}


def test_a_product_the_sign_in_left_out_offers_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    FakeGoogleWorkspace().install(monkeypatch, granted=("gmail", "calendar"))

    assert GoogleDriveTool().as_langchain_tools() == []
    assert GoogleSheetsTool().as_langchain_tools() == []


def test_drive_files_are_found_read_and_made(google, monkeypatch):
    tools = _tools(GoogleDriveTool(), monkeypatch)

    made = json.loads(tools["drive_create_file"].invoke({"title": "Notes", "text": "Buy milk"}))
    found = json.loads(tools["drive_search_files"].invoke({"query": "title contains 'Notes'"}))
    read = json.loads(tools["drive_read_file"].invoke({"file_id": made["id"]}))

    assert [item["title"] for item in found["files"]] == ["Notes"]
    assert read["fileContent"] == "Buy milk"
    [created] = [arguments for _product, name, arguments in google.calls if name == "create_file"]
    assert created == {"title": "Notes", "textContent": "Buy milk", "contentMimeType": "text/plain"}


def test_sharing_a_file_is_confirmed_with_google_only_by_the_persons_own_yes(google, monkeypatch):
    tools = _tools(GoogleDriveTool(), monkeypatch, ["drive_share_file"])
    monkeypatch.setattr(approval_gate, "decided_by", lambda: "person")

    tools["drive_share_file"].invoke({"file_id": "f1", "email": "amy@example.test"})

    assert google.answers == [("share_file", "ALLOW_ONCE")]
    assert google.shared == [{"fileId": "f1", "emailAddress": "amy@example.test", "role": "reader"}]


def _asked_by_google(monkeypatch) -> list[dict]:
    """The cards Google's confirmations put to the person themselves (person_approval), each answered yes."""
    shown: list[dict] = []
    monkeypatch.setattr(approval_gate, "decided_by", lambda: "reviewer")

    def person_approval(payload, **_kwargs):
        shown.append(payload)
        return True, approval_gate.APPROVAL_GIVEN

    monkeypatch.setattr(approval_gate, "person_approval", person_approval)
    return shown


def test_googles_confirmation_shows_what_changes_and_who_it_reaches_never_a_tool_name(google, monkeypatch):
    google.files["f1"] = {"title": "Q1 budget", "text": "…"}
    google.tasks["t9"] = {"title": "Renew passport", "completed": False, "deadlineDate": None}
    shown = _asked_by_google(monkeypatch)

    _tools(GoogleDriveTool(), monkeypatch, ["drive_share_file", "drive_trash_file"])["drive_share_file"].invoke(
        {"file_id": "f1", "email": "amy@example.test", "role": "writer"})
    _tools(GoogleTasksTool(), monkeypatch, ["tasks_delete"])["tasks_delete"].invoke({"task_id": "t9"})
    _tools(GoogleDriveTool(), monkeypatch, ["drive_trash_file"])["drive_trash_file"].invoke({"file_id": "f1"})

    assert [card["question"] for card in shown] == [
        "Share “Q1 budget” with amy@example.test?", "Delete “Renew passport”?", "Move “Q1 budget” to the bin?"]
    # The activity log's row names the step as under Ask, not only the product.
    assert [card["label"] for card in shown] == ["Share a Drive file", "Delete a task", "Move a Drive file to the bin"]
    assert "With: amy@example.test" in shown[0]["description"] and "They can: Edit" in shown[0]["description"]
    for card in shown:
        text = card["question"] + card["description"]
        assert not any(mark in text for mark in ("**", "`", "share_file", "delete_task", "trash_file"))


def test_a_card_without_a_title_to_read_still_says_what_it_does(google, monkeypatch):
    from row_bot.tools.google_workspace_tool import approval_card

    question, description, tells = approval_card("drive_share_file", {"file_id": "gone", "email": "ben@example.test"})
    added = approval_card("sheets_append_rows", {"spreadsheet_id": "s1", "range": "A1", "values": [[1]] * 5})

    assert (question, tells) == ("Share this file with ben@example.test?", True)
    assert "They can: View" in description
    assert added[0] == "Add 5 rows to this spreadsheet?" and added[1].endswith("…")
    assert approval_card("drive_read_file", {"file_id": "f1"}) is None, "a read asks nothing"


def test_docs_text_is_added_and_replaced(google, monkeypatch):
    google.docs["d1"] = "Hello world."
    tools = _tools(GoogleDocsTool(), monkeypatch)

    tools["docs_append_text"].invoke({"document_id": "d1", "text": " Bye."})
    tools["docs_replace_text"].invoke({"document_id": "d1", "find": "world", "replace_with": "team"})

    assert google.docs["d1"] == "Hello team. Bye."
    assert json.loads(tools["docs_read"].invoke({"document_id": "d1"}))["text"] == "Hello team. Bye."


def test_sheets_cells_are_read_set_and_appended(google, monkeypatch):
    tools = _tools(GoogleSheetsTool(), monkeypatch)
    where = {"spreadsheet_id": "s1", "range": "Sheet1!A1:B2"}

    tools["sheets_update_values"].invoke({**where, "values": [["Name", "Qty"]]})
    tools["sheets_append_rows"].invoke({**where, "values": [["Milk", 2]]})

    assert json.loads(tools["sheets_get_values"].invoke(where))["values"] == [["Name", "Qty"], ["Milk", 2]]


def test_tasks_are_added_listed_and_finished(google, monkeypatch):
    tools = _tools(GoogleTasksTool(), monkeypatch)

    made = json.loads(tools["tasks_create"].invoke({"title": "Book dentist", "due_date": "2027-01-04"}))
    listed = json.loads(tools["tasks_list"].invoke({}))
    tools["tasks_complete"].invoke({"task_id": made["id"]})

    assert [(item["title"], item["deadlineDate"]) for item in listed["tasks"]] == [("Book dentist", "2027-01-04")]
    assert "nothing found" in tools["tasks_list"].invoke({})
    assert [item["title"] for item in json.loads(tools["tasks_list"].invoke({"state": "COMPLETED"}))["tasks"]] == [
        "Book dentist"]


def test_a_refusal_reaches_the_model_in_words(google, monkeypatch):
    google.fail["list_tasks"] = (429, "Too many requests")

    said = json.loads(_tools(GoogleTasksTool(), monkeypatch)["tasks_list"].invoke({}))

    assert (said["ok"], said["error"]) == (False, "quota")


def test_every_google_tool_row_bot_offers_is_known_as_googles(google, monkeypatch):
    # A1: a chat is marked, its memories tagged and its Learning records dropped by these names. A new Google tool
    # left out of the list would bring Google's data in untagged.
    from row_bot import google_content
    from row_bot.tools import calendar_tool
    from row_bot.tools.gmail_tool import GmailTool

    gmail, calendar = GmailTool(), calendar_tool.CalendarTool()
    monkeypatch.setattr(gmail, "get_config", lambda key, default=None: [
        "search_gmail", "get_gmail_message", "get_gmail_thread", "create_gmail_draft", "send_gmail_message"])
    monkeypatch.setattr(calendar, "_get_selected_operations", lambda: list(calendar_tool.ALL_OPERATIONS))
    offered: set[str] = set()
    for tool in (gmail, calendar, GoogleDriveTool(), GoogleDocsTool(), GoogleSheetsTool(), GoogleTasksTool()):
        offered |= {item.name for item in tool.as_langchain_tools()} | set(tool.destructive_tool_names)

    assert offered <= google_content.GOOGLE_TOOLS, offered - google_content.GOOGLE_TOOLS
    assert {"drive_share_file", "drive_trash_file", "tasks_delete", "send_gmail_message"} <= offered


def test_a_chat_is_marked_once_a_google_tool_returns_in_it(google, monkeypatch, tmp_path):
    from row_bot import threads

    monkeypatch.setattr(threads, "DB_PATH", str(tmp_path / "threads.db"))
    for chat in ("mail", "failed", "plain"):
        threads.create_thread(chat, thread_id=chat, seed_default_skills=False)
    tools = _tools(GoogleDriveTool(), monkeypatch)

    monkeypatch.setattr("row_bot.tool_outputs.current_thread_id", lambda: "mail")
    tools["drive_search_files"].invoke({"query": "title contains 'Notes'"})
    monkeypatch.setattr("row_bot.tool_outputs.current_thread_id", lambda: "failed")
    google.fail["search_files"] = (429, "Too many requests")
    tools["drive_search_files"].invoke({"query": "title contains 'Notes'"})

    assert [threads.google_content(chat) for chat in ("mail", "failed", "plain")] == [True, False, False]
