"""A message sent while Row-Bot works joins the chat at the moment the running turn reads it.

Real graph, checkpoints, projection, queue and turns; only the model is scripted. Each test holds the turn at a
point and reads the chat as a page does.
"""
from __future__ import annotations

import json
import threading
import time

from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk
from langchain_core.tools import tool
from langgraph.types import interrupt
import pytest

from row_bot.projection.conversation import without_saved_steps
from tests.contracts.client_platform.test_headless_lifecycle import command, platform  # noqa: F401
from tests.helpers.client_platform_fakes import fixture_id
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = pytest.mark.subsystem
CHAT = "conversation-a"
ASKED, SENT = ("user", "Make a logo"), ("user", "Make it blue")
LOOKS, DRAWS, DONE = ("assistant", "First I look."), ("assistant", "Now I draw."), ("assistant", "Here it is.")


def _shown(rows: list[dict]) -> list[tuple[str, str]]:
    return [(row["role"], text) for row in rows if row["role"] != "tool"
            and (text := "".join(str(block.get("text") or "") for block in row["blocks"]))]


class Chat:
    """conversation-a with a turn that looks, draws and answers; ``look`` and the model calls can be held."""

    def __init__(self, platform, monkeypatch) -> None:
        from row_bot import agent, threads
        from row_bot.application import client_platform

        monkeypatch.setattr(client_platform, "client_platform_service", platform)
        self.platform = platform
        self.looking, self.looked = threading.Event(), threading.Event()
        self.answering, self.answer = threading.Event(), threading.Event()
        self.held_call = 2  # The model call that waits, the first one after the message is read.
        self.reads: list[list[tuple[str, str]]] = []
        chat = self

        @tool
        def look() -> str:
            """Look at the folder."""
            chat.looking.set()
            assert chat.looked.wait(10)
            return "Two files."

        @tool
        def draw() -> str:
            """Draw the logo."""
            return "Drawn."

        @tool
        def ask_first() -> str:
            """Ask before drawing."""
            return "Yes." if interrupt({"tool": "ask_first", "label": "Draw", "description": "Draw it?"}) else "No."

        class Held(ScriptedModel):
            def _stream(self, *args, **kwargs):
                """The next reply, word by word, as a provider streams it."""
                if len(self.seen) + 1 == chat.held_call:
                    chat.answering.set()
                    assert chat.answer.wait(10)
                message = self._generate(*args, **kwargs).generations[0].message
                for word in message.content.split(" "):
                    spaced = word if message.content.startswith(word) else f" {word}"
                    yield ChatGenerationChunk(message=AIMessageChunk(content=spaced, id=message.id))
                yield ChatGenerationChunk(message=AIMessageChunk(content="", id=message.id, tool_call_chunks=[
                    {"name": item["name"], "args": json.dumps(item["args"]), "id": item["id"], "index": index}
                    for index, item in enumerate(message.tool_calls)]))

        self.model = Held(responses=[asks(call("look", "c1"), content=LOOKS[1]), asks(call("draw", "c2"), content=DRAWS[1]),
                                     says(DONE[1])], seen=[])
        self.asks_first = asks(call("ask_first", "c2"), content=DRAWS[1])
        AgentTurns(monkeypatch, self.model, [look, draw, ask_first], thread_id=CHAT)
        threads._set_thread_model_override(CHAT, "fixture/model")
        platform.stream_factory, platform.resume_factory = agent.stream_agent, agent.resume_stream_agent
        notify = platform.projection._notify

        def read_when_pages_are_told(conversation_id, revision):
            if conversation_id == CHAT:  # A page follows the chat: it reads each change.
                self.reads.append(self.shown())
            return notify(conversation_id, revision)

        monkeypatch.setattr(platform.projection, "_notify", read_when_pages_are_told)

    def shown(self) -> list[tuple[str, str]]:
        """What a page that follows the chat holds."""
        return _shown(without_saved_steps(self.platform.projection.snapshot(CHAT)["rows"]))

    def opened(self) -> list[tuple[str, str]]:
        """The chat as a second window, or a reload, opens it now."""
        return _shown(self.platform.snapshot(CHAT)["rows"])

    def waiting(self) -> list[str]:
        from row_bot.application import client_queue

        return [item.text for item in client_queue.read_queue(self.platform, CHAT, waiting=True).items]

    def do(self, kind: str, key: str, payload: dict) -> dict:
        from row_bot import threads

        revision = str(threads.get_thread_composer_context(CHAT)["client_revision"])
        return self.platform.execute(owner_id="owner", idempotency_key=key, target=CHAT,
                                     command=command(kind, key, payload, revision))

    def start(self) -> None:
        self.do("conversation.submit", "first", {
            "text": ASKED[1], "attachment_refs": [],
            "model_selection": {"provider_id": "fixture", "model_ref": "fixture/model"}})
        assert self.looking.wait(10)

    def send_while_it_works(self, text: str = SENT[1], key: str = "meanwhile") -> None:
        self.do("conversation.steer", key, {"steering_id": fixture_id(key), "text": text})

    def ends(self) -> None:
        for handle in self.platform.registry.active(CHAT):
            assert handle.producer_done.wait(10)

    def until(self, shown: list[tuple[str, str]]) -> None:
        deadline = time.monotonic() + 10
        while self.shown() != shown and time.monotonic() < deadline:
            time.sleep(0.01)
        assert self.shown() == shown

    def was_steady(self) -> None:
        """No read showed anything twice, out of place, or gone again (a reply shows as far as it is written)."""
        order = [ASKED, LOOKS, SENT, DRAWS, DONE]
        before: list[int] = []
        for read in self.reads:
            places = [next(place for place, (role, text) in enumerate(order)
                           if role == shown[0] and (text.startswith(shown[1]) or shown[1].startswith(text)))
                      for shown in read]
            assert places == sorted(set(places)), read
            assert set(before) <= set(places), f"Something left the chat: {read}"
            before = places
        assert order.index(SENT) in before


@pytest.fixture
def chat(platform, monkeypatch):  # noqa: F811
    chat = Chat(platform, monkeypatch)
    chat.start()
    yield chat
    chat.looked.set()
    chat.answer.set()
    chat.ends()


def test_a_message_is_the_persons_own_as_soon_as_the_turn_reads_it(chat):
    chat.send_while_it_works()
    assert chat.waiting() == [SENT[1]]
    assert SENT not in chat.shown()

    chat.looked.set()
    assert chat.answering.wait(10)
    chat.until([ASKED, LOOKS, SENT])
    assert chat.waiting() == []
    assert chat.opened() == [ASKED, LOOKS, SENT]

    chat.answer.set()
    chat.ends()
    assert chat.shown() == chat.opened() == [ASKED, LOOKS, SENT, DRAWS, DONE]
    chat.was_steady()


def test_the_chat_opened_again_later_in_the_turn_shows_each_step_once_in_its_place(chat):
    chat.held_call = 3
    chat.send_while_it_works()
    chat.looked.set()
    assert chat.answering.wait(10)
    chat.until([ASKED, LOOKS, SENT, DRAWS])
    assert chat.opened() == [ASKED, LOOKS, SENT, DRAWS]
    chat.answer.set()
    chat.ends()
    assert chat.opened() == [ASKED, LOOKS, SENT, DRAWS, DONE]
    chat.was_steady()


def test_stop_keeps_a_message_the_turn_had_read(chat):
    chat.send_while_it_works()
    chat.looked.set()
    assert chat.answering.wait(10)
    chat.until([ASKED, LOOKS, SENT])
    chat.do("conversation.stop", "stop", {})
    chat.answer.set()
    chat.ends()
    assert chat.opened()[:3] == [ASKED, LOOKS, SENT]
    assert chat.waiting() == []
    chat.was_steady()


def test_stop_while_the_message_is_being_read_never_loses_it(chat, monkeypatch):
    """The step that reads it is never saved: the chat keeps the message all the same."""
    from row_bot.application import client_queue

    take = client_queue.take

    def stopped_as_it_reads(handle, waiting):
        taken = take(handle, waiting)
        if taken:
            handle.cancel_scope.cancel()
        return taken

    monkeypatch.setattr(client_queue, "take", stopped_as_it_reads)
    chat.send_while_it_works()
    chat.looked.set()
    chat.ends()
    assert chat.opened() == [ASKED, LOOKS, SENT]
    assert chat.waiting() == []


def test_a_message_read_before_an_approval_stays_in_its_place_when_the_turn_goes_on(chat):
    chat.model.responses[1] = chat.asks_first
    chat.held_call = 3
    chat.send_while_it_works()
    chat.looked.set()
    chat.ends()
    generation = chat.platform.snapshot(CHAT)["generation"]
    assert generation["status"] == "waiting_approval"
    assert chat.opened() == [ASKED, LOOKS, SENT, DRAWS]

    chat.platform._resolve_approval(generation["approval_id"], {"decision": "approve"})
    assert chat.answering.wait(10)
    assert chat.opened() == [ASKED, LOOKS, SENT, DRAWS]
    chat.answer.set()
    chat.ends()
    assert chat.opened() == [ASKED, LOOKS, SENT, DRAWS, DONE]
    chat.was_steady()


def test_two_messages_are_read_together_in_the_order_they_were_sent(chat):
    chat.send_while_it_works()
    chat.send_while_it_works("And round", "second")
    chat.looked.set()
    assert chat.answering.wait(10)
    chat.until([ASKED, LOOKS, SENT, ("user", "And round")])
    assert chat.waiting() == []
