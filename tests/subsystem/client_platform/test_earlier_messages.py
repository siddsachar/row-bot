"""Scrolling up a long chat: what is read, and that it never skips or repeats a message."""
from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from row_bot import threads
from row_bot.application.conversation_search import history_window
from row_bot.runtime.checkpoint_reader import BlobReader
from tests.subsystem.client_protocol.test_protocol_application import service  # noqa: F401


def _messages(first: int, last: int, text: str = "") -> list:
    return [(AIMessage if number % 2 else HumanMessage)(id=f"m{number}", content=f"Message {number} {text}")
            for number in range(first, last)]


def _chat(count: int, text: str = "") -> str:
    conversation = threads.create_thread("A long chat", seed_default_skills=False)
    threads.append_checkpoint_messages(conversation, _messages(0, count, text))
    return conversation


def _ids(page: dict) -> list[str]:
    return [row["message_id"] for row in page["rows"]]


def _scroll_up(service, conversation: str, between=lambda: None) -> list[str]:
    """Every message, as the client gathers them: the latest page, then what is before its first one."""
    page = history_window(service, conversation)
    shown = _ids(page)
    while page["previous_cursor"]:
        between()
        page = history_window(service, conversation, message_id=shown[0], cursor=page["previous_cursor"])
        assert _ids(page)[-1] == shown[0]
        shown = _ids(page)[:-1] + shown
    return shown


def test_scrolling_up_reads_every_message_once(service):
    conversation = _chat(430)
    assert _scroll_up(service, conversation) == [f"m{number}" for number in range(430)]


def test_a_chat_that_changes_meanwhile_is_still_read_in_order(service):
    conversation = _chat(430)
    changes = iter([
        lambda: threads.append_checkpoint_messages(conversation, _messages(430, 470)),
        lambda: threads.remove_latest_checkpoint_ai_message(conversation, "Message 469 "),
    ])
    shown = _scroll_up(service, conversation, lambda: next(changes, lambda: True)() or pytest.fail("not changed"))
    assert shown == [f"m{number}" for number in range(430)]


def test_large_messages_leave_no_gap(service):
    conversation = _chat(60, "x" * 60_000)
    assert _ids(history_window(service, conversation))[-1] == "m59"
    assert _scroll_up(service, conversation) == [f"m{number}" for number in range(60)]


def test_older_messages_cost_the_same_wherever_they_are(service, monkeypatch):
    conversation = _chat(3000)
    read = BlobReader.message
    counted = []
    monkeypatch.setattr(BlobReader, "message", lambda self, at: counted.append(at) or read(self, at))
    page = history_window(service, conversation)
    costs = []
    for _ in range(8):
        counted.clear()
        page = history_window(service, conversation, message_id=_ids(page)[0], cursor=page["previous_cursor"])
        costs.append(len(counted))
    assert max(costs) <= 1000


@pytest.mark.parametrize("cursor", ["", "another-chat"])
def test_a_place_that_is_not_this_message_s_is_only_a_slower_start(service, cursor):
    conversation = _chat(400)
    other = history_window(service, _chat(300))["previous_cursor"]
    page = history_window(service, conversation, message_id="m40", cursor=other if cursor else None)
    assert "m39" in _ids(page) and "m40" in _ids(page)
