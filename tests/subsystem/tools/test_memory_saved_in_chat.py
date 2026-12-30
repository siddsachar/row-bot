"""A memory the agent saves names the chat it was saved in (5.6 F2), so forgetting that chat forgets it; an
incognito chat is never named. The tool's answer is the same either way: nothing new reaches the model."""
from __future__ import annotations

import json

import pytest

from tests.fixtures.memory_stack import fresh_memory_stack

pytestmark = pytest.mark.subsystem


@pytest.fixture
def tool(tmp_path, monkeypatch, reload_for_data_dir):
    stack = fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir)
    memory_tool = stack["memory_tool"]
    monkeypatch.setattr(memory_tool, "_check_contradiction", lambda *_args, **_kwargs: None)
    return stack


def in_chat(monkeypatch, chat_id: str, *, incognito: bool) -> None:
    from row_bot import threads, tool_outputs

    monkeypatch.setattr(tool_outputs, "current_thread_id", lambda: chat_id)
    monkeypatch.setattr(threads, "incognito_state", lambda _chat: threads.IncognitoState(incognito, None))


def saved_properties(stack, subject: str) -> dict:
    props = stack["memory"].find_by_subject(None, subject)["properties"]
    return json.loads(props) if isinstance(props, str) else props


def test_a_save_in_a_chat_records_that_chat_and_answers_as_before(tool, monkeypatch):
    in_chat(monkeypatch, "chat-trip", incognito=False)

    answer = tool["memory_tool"]._save_memory("preference", "Vegetarian", "Eats no meat.")

    assert answer.startswith("Memory saved successfully") and "chat-trip" not in answer
    assert saved_properties(tool, "Vegetarian")["source_thread_id"] == "chat-trip"


def test_a_save_the_person_approved_in_an_incognito_chat_names_no_chat(tool, monkeypatch):
    in_chat(monkeypatch, "chat-private", incognito=True)
    # The person chose Save on the incognito card.
    monkeypatch.setattr(tool["memory_tool"], "_incognito_hold", lambda *_args: None)

    answer = tool["memory_tool"]._save_memory("fact", "Gift idea", "A red scarf.")

    assert answer.startswith("Memory saved successfully")
    assert "source_thread_id" not in saved_properties(tool, "Gift idea")


def test_a_save_outside_any_chat_names_none(tool, monkeypatch):
    in_chat(monkeypatch, "", incognito=False)

    tool["memory_tool"]._save_memory("fact", "Has a cat", "Named Miso.")

    assert "source_thread_id" not in saved_properties(tool, "Has a cat")
