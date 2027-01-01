"""Approvals answered by voice (VD4) go through the card's own command, and only for what can be undone.

The real conversation owner with scripted agent streams and disposable data; no audio or model.
"""
# ruff: noqa: F811 -- shared isolated fixture.
from __future__ import annotations

import threading
from types import SimpleNamespace
from uuid import uuid4

import pytest

from row_bot.voice.approvals import approval_notice, voice_may_answer
from row_bot.voice.client_duplex import ConversationVoiceHost
from tests.subsystem.client_protocol.test_protocol_application import service  # noqa: F401
from tests.subsystem.voice.test_client_voice_admission import setup

pytestmark = pytest.mark.subsystem

MOVE = {"tool": "workspace_move_file", "label": "Move / rename file",
        "description": "Move / rename file: source_path='a.md', destination_path='notes/a.md'",
        "args": {"source_path": "a.md", "destination_path": "notes/a.md"}}
DELETE = {"tool": "workspace_file_delete", "label": "Delete file", "description": "Delete file: 'a.md'",
          "args": {"path": "a.md"}}


def _waiting(service, item: dict):
    """A spoken turn whose run stops at one approval card; returns the adapter, owner, card id and answers."""
    adapter, owner, _lease = setup(service)
    answers: list[bool] = []

    def stream(_text, _enabled, _config, *, stop_event=None):
        yield "interrupt", [{"__interrupt_id": "card-1", **item}]

    def resume(_enabled, _config, approved, *, interrupt_ids=None, stop_event=None):
        answers.append(approved)
        yield "done", "Done."

    service.stream_factory, service.resume_factory = stream, resume
    run = adapter.submit(owner, "Tidy my files", str(uuid4()), lambda: None)
    handle = service.registry.conversation_generation(owner.conversation_id, run)
    assert handle.producer_done.wait(5) and handle.approval_id
    return adapter, owner, handle.approval_id, answers


def _status(service, approval_id: str) -> str:
    return service.get_approval(approval_id)["status"]


def _host(service, adapter, owner) -> ConversationVoiceHost:
    """A voice session that never heard of the card: one that came back, or a new one."""
    transport = SimpleNamespace(_admission=adapter, coordinator=service.dictation.coordinator, _clock=lambda: 0.0,
                                _lease=lambda *_args: SimpleNamespace(last_activity=0.0))
    return ConversationVoiceHost(transport, owner, SimpleNamespace(voice_session_id=1), lambda: None)


def _resumed(service, owner) -> None:
    for handle in service.registry.active(owner.conversation_id):
        assert handle.producer_done.wait(5)


@pytest.mark.parametrize("approve", [True, False])
def test_a_spoken_answer_to_an_undoable_action_resolves_it_like_a_tap(service, approve):
    adapter, owner, approval, answers = _waiting(service, MOVE)
    assert adapter.answer_approval(owner, approval, approve, str(uuid4()), lambda: None) == "answered"
    _resumed(service, owner)
    assert answers == [approve]
    assert _status(service, approval) != "pending"
    # Answered once: the same card cannot be answered again, by voice or by a tap.
    assert adapter.answer_approval(owner, approval, True, str(uuid4()), lambda: None) == "gone"


def test_a_destructive_action_is_never_answered_by_voice(service):
    adapter, owner, approval, answers = _waiting(service, DELETE)
    assert adapter.answer_approval(owner, approval, True, str(uuid4()), lambda: None) == "tap"
    assert answers == [] and _status(service, approval) == "pending"


def test_two_waiting_approvals_are_left_to_the_cards(service):
    from row_bot import tasks

    adapter, owner, approval, answers = _waiting(service, MOVE)
    tasks.create_approval_request("pass-x", "", "conversation", "Another card", resume_kind="conversation",
                                  source_thread_id=owner.conversation_id, parent_thread_id=owner.conversation_id)
    assert adapter.answer_approval(owner, approval, True, str(uuid4()), lambda: None) == "tap"
    assert answers == [] and _status(service, approval) == "pending"


def test_a_withdrawn_card_cannot_be_answered(service):
    adapter, owner, approval, answers = _waiting(service, MOVE)
    service.stop_conversation(owner.conversation_id)
    assert adapter.answer_approval(owner, approval, True, str(uuid4()), lambda: None) == "gone"
    assert answers == []


def test_a_yes_to_a_session_that_never_asked_about_the_card_answers_nothing(service):
    """After a reconnect the new session knows no card: a yes is a message, which replaces the turn that waited."""
    adapter, owner, approval, answers = _waiting(service, MOVE)
    said: list[str] = []

    def stream(text, _enabled, _config, *, stop_event=None):
        said.append(text)
        yield "done", "Yes to what?"

    service.stream_factory = stream
    assert _host(service, adapter, owner).take_turn("yes", str(uuid4())).kind == "submitted"
    _resumed(service, owner)
    assert said == ["yes"] and answers == []
    assert _status(service, approval) == "cancelled"


def test_a_yes_said_while_the_turn_that_asked_still_ends_waits_as_a_follow_up(service):
    """The card is up, but its turn has not let go of the chat yet: the words wait their turn and the card waits on."""
    adapter, owner, _lease = setup(service)
    asked, ending, answers = threading.Event(), threading.Event(), []

    def stream(_text, _enabled, _config, *, stop_event=None):
        yield "interrupt", [{"__interrupt_id": "card-1", **MOVE}]
        asked.set()
        assert ending.wait(30)

    def resume(_enabled, _config, approved, *, interrupt_ids=None, stop_event=None):
        answers.append(approved)
        yield "done", "Done."

    service.stream_factory, service.resume_factory = stream, resume
    run = adapter.submit(owner, "Tidy my files", str(uuid4()), lambda: None)
    handle = service.registry.conversation_generation(owner.conversation_id, run)
    try:
        assert asked.wait(5)
        outcome = _host(service, adapter, owner).take_turn("Yes, go ahead.", str(uuid4()))
    finally:
        ending.set()
    assert (outcome.kind, outcome.control) == ("control", "follow_up")
    assert handle.producer_done.wait(5)
    assert answers == [] and _status(service, handle.approval_id) == "pending"


@pytest.mark.parametrize("item, voice", [
    (MOVE, True),
    ({"tool": "create_calendar_event", "label": "Create an event"}, True),
    ({"tool": "create_calendar_event", "label": "Create an event", "description": "Lunch. " * 200}, False),
    (DELETE, False),
    ({"tool": "send_gmail_message", "label": "Send email"}, False),
    ({"tool": "outlook_cancel_event", "label": "Cancel an event"}, False),
    ({"tool": "workspace_write_file", "label": "Change files outside the workspace?"}, False),
    ({"tool": "create_calendar_event", "label": "Create an event", "risk_class": "high"}, False),
    ({"tool": "run_command", "label": "Run command", "args": {"command": "ls"}}, False),
    ({"tool": "mcp_notion_update_page", "label": "Update page"}, False),
    ({"tool": "generate_image", "label": "Make a picture", "price": {"amount": 0.04}}, False),
    ({"tool": "save_memory", "label": "Save", "person_only": True, "binding": "b"}, False),
    ({"tool": "x_post", "label": "Post", "x_post": {"text": "hi"}}, False),
    ({"tool": "row_bot_update_setting", "label": "Change a setting", "change": {"key": "k"}}, False),
])
def test_only_one_action_that_can_be_undone_may_be_answered_by_voice(item, voice):
    assert voice_may_answer([item]) is voice
    assert voice_may_answer([MOVE, MOVE]) is False


def test_the_voice_notice_carries_what_the_card_shows_and_a_spoken_fallback():
    # The card's own fields, from the same projection the card reads: the client words the title from them.
    assert approval_notice([MOVE], "a-1") == {
        "approval_id": "a-1", "voice": True, "fallback": "Move / rename file?",
        "card": {"action_label": "workspace_move_file", "question": ""}}
    sent = approval_notice([{"tool": "send_file", "label": "Send a file", "question": "Send report.pdf to Telegram?"}],
                           "a-2")
    assert sent["voice"] is False and sent["card"]["question"] == "Send report.pdf to Telegram?"
    assert sent["fallback"] == "Send report.pdf to Telegram?"
    assert approval_notice([MOVE, DELETE], "a-3")["voice"] is False
    assert approval_notice([MOVE], "") is None


@pytest.mark.parametrize("title, voice, said", [
    ("Move a file?", True, "I need your OK. Move a file? Say yes or no, or tap the card."),
    ("Send an email?", False, "I need your OK. Send an email? Tap Approve on the screen."),
    ("Move / rename file?", True, "I need your OK. Move or rename file? Say yes or no, or tap the card."),
    ("Replace notes/a.md in the workspace?", False,
     "I need your OK. Replace notes a.md in the workspace? Tap Approve on the screen."),
])
def test_a_spoken_summary_says_the_title_and_never_a_symbol(title, voice, said):
    from row_bot.voice.engine.spoken import approval_summary

    assert approval_summary(title, voice) == said
    assert "/" not in said
