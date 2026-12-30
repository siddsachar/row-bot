"""Gmail's tools over Google's Gmail MCP server (G2), against a fake of it: what the model sends and reads."""

from __future__ import annotations

import base64
import json
from typing import Any

import pytest
from langchain_core.tools import StructuredTool

from row_bot.tools.gmail_tool import GmailTool, _CreateDraftInput, _SendMessageInput
from tests.helpers.fake_google_mcp import FakeGoogleWorkspace


def _tool(name: str, schema) -> StructuredTool:
    def _run(**kwargs: Any) -> str:
        return str(kwargs)

    return StructuredTool.from_function(
        func=_run,
        name=name,
        description=f"{name} schema contract",
        args_schema=schema,
    )


def test_gmail_recipient_fields_advertise_typed_arrays() -> None:
    for schema in (_CreateDraftInput, _SendMessageInput):
        properties = schema.model_json_schema()["properties"]
        assert properties["to"]["type"] == "array"
        assert properties["to"]["items"] == {"type": "string"}
        for field_name in ("cc", "bcc"):
            array_branch = next(
                branch
                for branch in properties[field_name]["anyOf"]
                if branch.get("type") == "array"
            )
            assert array_branch["items"] == {"type": "string"}


def test_gmail_recipient_fields_keep_legacy_scalar_inputs() -> None:
    model = _CreateDraftInput.model_validate({
        "message": "Hello",
        "subject": "Subject",
        "to": "to@example.com",
        "cc": "cc@example.com",
        "bcc": ["bcc@example.com"],
    })

    assert model.to == ["to@example.com"]
    assert model.cc == ["cc@example.com"]
    assert model.bcc == ["bcc@example.com"]


def test_gmail_tools_retain_items_after_locked_google_conversion() -> None:
    from google.genai import types
    from langchain_google_genai._function_utils import convert_to_genai_function_declarations

    converted_tools = convert_to_genai_function_declarations([
        _tool("create_gmail_draft", _CreateDraftInput),
        _tool("send_gmail_message", _SendMessageInput),
    ])
    declarations = [
        declaration
        for converted_tool in converted_tools
        for declaration in (converted_tool.function_declarations or ())
    ]

    for declaration in declarations:
        properties = declaration.parameters.model_dump(exclude_none=True)["properties"]
        for field_name in ("to", "cc", "bcc", "attachments"):
            assert properties[field_name]["type"] == types.Type.ARRAY
            assert properties[field_name]["items"]["type"] == types.Type.STRING


@pytest.fixture
def gmail(tmp_path, monkeypatch):
    """Gmail's tools, every one chosen, on a fake Gmail with one two-message thread."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    fake = FakeGoogleWorkspace().install(monkeypatch)
    fake.add_message("t1", sender="billing@example.test", subject="Invoice", date="2026-12-20T09:00:00Z",
                     body="Total 42")
    fake.add_message("t1", sender="me@example.test", subject="Re: Invoice", date="2026-12-20T10:00:00Z",
                     body="Paid", to=("billing@example.test",), sent=True)
    tool = GmailTool()
    monkeypatch.setattr(tool, "get_config", lambda key, default=None: [
        "search_gmail", "get_gmail_message", "get_gmail_thread", "create_gmail_draft", "send_gmail_message"])
    fake.tools = {item.name: item for item in tool.as_langchain_tools()}
    return fake


def test_gmail_reads_return_messages_threads_and_their_text(gmail) -> None:
    tools = gmail.tools
    found = json.loads(tools["search_gmail"].invoke({"query": "invoice", "max_results": 1}))
    assert [(item["threadId"], item["subject"], item["sender"]) for item in found] == [
        ("t1", "Invoice", "billing@example.test")]
    threads = json.loads(tools["search_gmail"].invoke({"query": "invoice", "resource": "threads"}))
    assert [thread["id"] for thread in threads] == ["t1"]
    assert [item["snippet"] for item in threads[0]["messages"]] == ["Total 42", "Paid"]
    message_id = threads[0]["messages"][1]["id"]
    message = json.loads(tools["get_gmail_message"].invoke({"message_id": message_id}))
    assert (message["subject"], message["body"], message["to"]) == ("Re: Invoice", "Paid", ["billing@example.test"])
    thread = json.loads(tools["get_gmail_thread"].invoke({"thread_id": "t1"}))
    assert [item["subject"] for item in thread["messages"]] == ["Invoice", "Re: Invoice"]
    assert gmail.answers == [], "reads never ask Google to confirm anything"


def test_a_search_that_finds_nothing_says_so_in_words(gmail) -> None:
    assert gmail.tools["search_gmail"].invoke({"query": "nothing-like-this"}).startswith("No emails were found")


def test_a_draft_goes_to_googles_server_with_its_recipients_and_attachment(gmail, tmp_path) -> None:
    report = tmp_path / "report.txt"
    report.write_text("figures", encoding="utf-8", newline="\n")

    said = gmail.tools["create_gmail_draft"].invoke({
        "to": "amy@example.test", "cc": ["ben@example.test"], "subject": "Report", "message": "Attached.",
        "attachments": [str(report), str(tmp_path / "missing.pdf")]})

    assert said.startswith("Draft created with 1 attachment(s). Draft Id: d")
    assert "Not found, so not attached: " in said
    [draft] = gmail.drafts
    assert (draft["to"], draft["cc"], draft["subject"], draft["body"]) == (
        ["amy@example.test"], ["ben@example.test"], "Report", "Attached.")
    assert "bcc" not in draft, "unset fields are left out, not sent as null"
    [attached] = draft["attachments"]
    assert (attached["filename"], attached["mimeType"]) == ("report.txt", "text/plain")
    assert base64.b64decode(attached["content"]) == b"figures"


def test_a_reply_names_the_message_it_answers_so_google_keeps_it_in_that_conversation(gmail) -> None:
    [first, _ours] = gmail.threads["t1"]

    gmail.tools["create_gmail_draft"].invoke({"to": ["billing@example.test"], "subject": "Re: Invoice",
                                              "message": "Thanks.", "reply_to_message_id": first["id"]})

    gmail.tools["create_gmail_draft"].invoke({"to": ["a@example.test"], "subject": "New", "message": "Hi"})

    [reply, new] = gmail.drafts
    assert reply["replyToMessageId"] == first["id"]
    assert "replyToMessageId" not in new, "a new email starts its own conversation"


def test_googles_refusal_reaches_the_model_as_words(gmail) -> None:
    gmail.fail["get_thread"] = (403, "The caller does not have permission")

    said = json.loads(gmail.tools["get_gmail_thread"].invoke({"thread_id": "t1"}))

    assert (said["ok"], said["error"]) == (False, "refused")
    assert "Sign in again to Google" in said["detail"]


def test_no_gmail_tools_without_googles_gmail_access(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    FakeGoogleWorkspace().install(monkeypatch, granted=("calendar",))

    assert GmailTool().as_langchain_tools() == []
