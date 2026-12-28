"""A message or an answer sent to a sandbox's chat holds its turn to the level it came with, and only ever narrows."""
from __future__ import annotations

import pytest

from row_bot.approval_policy import stricter_approval_mode
from row_bot.threads import approval_levels_in_use
from tests.helpers.client_platform_fakes import ScriptedAgentStream
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_sandbox_chat import MODEL, _answer, _email, _sandbox, _tone

pytestmark = pytest.mark.subsystem


def _scripted(service, *scripts) -> list[tuple[str, str]]:  # noqa: F811
    """The sandbox's model answers from *scripts*; (its level, what it is held to) for each turn it ran."""
    fake, ran = ScriptedAgentStream(*scripts), []

    def note(config: dict) -> None:
        found = config["configurable"]
        ran.append((found["approval_mode"], found.get("level_limit", "")))

    def stream(text, tools, config, **kwargs):
        note(config)
        return fake.stream(text, tools, config, **kwargs)

    def resume(tools, config, approved, *, resume_values=None, **kwargs):
        note(config)
        return fake.resume(tools, config, approved, **kwargs)

    service.stream_factory, service.resume_factory = stream, resume
    return ran


def _at(chat: str, level: str) -> None:
    from row_bot.threads import _set_thread_approval_mode

    _set_thread_approval_mode(chat, level)


@pytest.mark.parametrize(("chat_is", "sent_at"), [
    ("auto", "block"), ("auto", "approve"), ("full", "auto"), ("approve", "auto"), ("block", "full"), ("auto", "")])
def test_a_message_runs_at_the_stricter_of_the_two_levels(service, chat_is, sent_at):  # noqa: F811
    ran = _scripted(service, _answer("Hello.", "one"), _answer("Done.", "two"), _answer("Mine.", "three"))
    with _client(service) as client:
        box = _sandbox(client)
        chat = box.send("Hi", MODEL).chat
        _at(chat, chat_is)
        assert chat_is in approval_levels_in_use()
        box.send("Tidy the orders", MODEL, chat, level=sent_at)
        box.send("The person's own next message", MODEL, chat)
    expected = stricter_approval_mode(chat_is, sent_at) if sent_at else chat_is
    assert ran[1] == (expected, sent_at)
    assert ran[2] == (chat_is, ""), "the person's own next message is not held"


@pytest.mark.parametrize("asked", [_email("customer@example.test"), _tone("Warm", "Brief")])
@pytest.mark.parametrize(("sent_at", "answered_at", "goes_on_at"), [
    ("auto", "approve", "approve"),  # The chat became stricter while it waited.
    ("approve", "auto", "approve"),  # A looser answer never loosens the turn.
    ("approve", "", "approve")])  # Answered in the sandbox's own window: the turn it was.
def test_a_turn_that_waited_goes_on_at_the_strictest(service, asked, sent_at, answered_at, goes_on_at):  # noqa: F811
    ran = _scripted(service, _answer("Hello.", "zero"), (("interrupt", [{"__interrupt_id": "asked", **asked}]),),
                    _answer("Went on.", "after"))
    with _client(service) as client:
        box = _sandbox(client)
        chat = box.send("Hi", MODEL).chat
        _at(chat, "auto")
        [waiting] = box.send("Reply to them", MODEL, chat, level=sent_at).waiting
        view = box.approval(waiting.approval_id)
        box.resolve(waiting.approval_id, view, approve=True, level=answered_at,
                    answers=[{"choices": [0], "other": ""}] if view.get("questions") else None)
        assert box.follow(chat).reply == "Went on."
    assert ran[2] == (goes_on_at, goes_on_at)


def test_a_held_turn_is_never_loosened_by_the_chats_own_control_meanwhile():
    from row_bot import turn_approval

    person = {"turn_kind": "", "approval_turn": {"since": 1}}
    assert turn_approval.starting("approve", person).follows is True
    assert turn_approval.starting("approve", {**person, "level_limit": "approve"}).follows is False
