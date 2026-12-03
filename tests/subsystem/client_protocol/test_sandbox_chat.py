"""SB7/SB5: Row-Bot drives a sandbox's chats through the sandbox's own client API, as a signed-in window does.

The sandbox here is the real client platform with a scripted model: a message makes or continues one of its
chats, the reply comes back once its turn ends, and an approval it waits on is answered with the person's own
choice, through its own approval route (nonce and revision checked there).
"""
from __future__ import annotations

import time

import pytest

from row_bot import sandbox_chat
from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401

pytestmark = pytest.mark.subsystem

MODEL = "model:openai:gpt-5.5"


def _answer(text: str, message_id: str) -> tuple:
    from langchain_core.messages import AIMessage

    return (("token", text), CheckpointCommit((AIMessage(id=message_id, content=text),), message_id), ("done", None))


def _sandbox(client) -> sandbox_chat.SandboxClient:
    """The host's client of the sandbox, over the test client (its session cookie kept)."""

    def request(method, path, body, headers):
        response = client.request(method, path, json=body, headers=headers)
        try:
            return response.status_code, response.json()
        except ValueError:
            return response.status_code, None

    made = sandbox_chat.SandboxClient(request, "http://localhost", sleep=lambda _seconds: time.sleep(0.05))
    made.handshake()
    return made


@pytest.mark.slow
def test_a_message_makes_a_chat_there_and_comes_back_with_its_reply_then_the_chat_goes_on(service):
    fake = ScriptedAgentStream(_answer("Three orders came in; two need a reply.", "first"),
                               _answer("Replied to both.", "second"))
    service.stream_factory = fake.stream
    with _client(service) as client:
        sandbox = _sandbox(client)
        first = sandbox.send("How many orders came in today?", MODEL)
        assert first == sandbox_chat.Exchange(chat=first.chat, reply="Three orders came in; two need a reply.")
        [made] = service.list_conversations()["items"]
        assert made["id"] == first.chat and made["title"] == "How many orders came in today?"

        second = sandbox.send("Reply to them.", MODEL, first.chat)
        assert second.chat == first.chat and second.reply == "Replied to both.", "only what it said since"
        assert len(fake.calls) == 2
        assert len(service.list_conversations()["items"]) == 1


def test_what_its_chat_waits_on_comes_back_and_the_persons_choice_goes_through_its_own_approval(service):
    fake = ScriptedAgentStream(
        (("interrupt", [{"__interrupt_id": "send-email", "tool": "send_email", "label": "Send an email",
                         "args": {"to": "customer@example.test"}}]),),
        _answer("Sent the reply to the customer.", "after"),
    )
    service.stream_factory, service.resume_factory = fake.stream, fake.resume
    with _client(service) as client:
        sandbox = _sandbox(client)
        asked = sandbox.send("Run the Email replies workflow now.", MODEL)
        [waiting] = asked.waiting
        assert (waiting.kind, waiting.chat) == ("approval", asked.chat) and not asked.working
        assert sandbox.waiting() == [waiting], "every chat's, for answer"

        view = sandbox.approval(waiting.approval_id)
        sandbox.resolve(waiting.approval_id, view, approve=True)
        done = sandbox.follow(asked.chat)
        assert done.reply == "Sent the reply to the customer." and done.waiting == []
        assert fake.calls[1]["approved"] is True

        with pytest.raises(sandbox_chat.SandboxChatError):  # Its nonce and revision were spent.
            sandbox.resolve(waiting.approval_id, view, approve=False)


def test_a_chat_still_answering_says_so_and_a_new_message_there_waits_its_turn(service):
    from tests.helpers.client_platform_fakes import StreamBarrier

    barrier = StreamBarrier()
    fake = ScriptedAgentStream((("token", "Working"), barrier, *_answer("Done.", "late")))
    service.stream_factory = fake.stream
    clock = iter(range(0, 1000, 60))
    with _client(service) as client:
        sandbox = _sandbox(client)
        sandbox._clock = lambda: float(next(clock))
        busy = sandbox.send("Film a long demo.", MODEL, seconds=90)
        assert busy.working and busy.waiting == []
        with pytest.raises(sandbox_chat.SandboxChatError, match="still answering"):
            sandbox.send("And another.", MODEL, busy.chat)
        barrier.release.set()
        sandbox._clock = lambda: 0.0
        assert sandbox.follow(busy.chat).reply == "Done."


def test_a_sandbox_with_no_model_is_never_sent_anything(service):
    with _client(service) as client:
        with pytest.raises(sandbox_chat.SandboxChatError, match="no model yet"):
            _sandbox(client).send("Hello", "")
    assert service.list_conversations()["items"] == []


def test_a_question_it_asks_is_answered_with_the_persons_choice(service):
    from row_bot import questions

    asked = questions.card(questions.normalize([{"header": "Tone", "question": "Which tone for the replies?",
                                                 "options": [{"label": "Warm"}, {"label": "Brief"}]}]))
    fake = ScriptedAgentStream((("interrupt", [{"__interrupt_id": "tone", **asked}]),),
                               _answer("Warm replies drafted.", "tone-done"))
    resumed: list = []
    service.stream_factory = fake.stream
    service.resume_factory = lambda *args, resume_values=None, **kwargs: (
        resumed.append(resume_values) or fake.resume(*args, **kwargs))
    with _client(service) as client:
        sandbox = _sandbox(client)
        sent = sandbox.send("Draft replies.", MODEL)
        [waiting] = sent.waiting
        assert waiting.kind == "question"
        view = sandbox.approval(waiting.approval_id)
        assert [option["label"] for option in view["questions"][0]["options"]] == ["Warm", "Brief"]
        sandbox.resolve(waiting.approval_id, view, approve=True, answers=[{"choices": [0], "other": ""}])
        assert sandbox.follow(sent.chat).reply == "Warm replies drafted."
        assert resumed == [{"tone": {"row_bot_answer": "answered", "answers": [{"choices": [0], "other": ""}]}}],             "the person's choice (Warm) is what it goes on with"
