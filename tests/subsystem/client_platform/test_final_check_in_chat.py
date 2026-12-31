"""The check of a finished job in the app's chat (5.6): one answer, the first one with the check's steps, and that one as
the answer again whenever the check ends without a reply (Stop, a quit, a crash).

Real service, admission, checkpoint and projection owners, and the real Agent graph on a scripted streaming model.
"""
from __future__ import annotations

import threading
from types import SimpleNamespace

from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langgraph.types import interrupt
import pytest

from tests.contracts.client_platform.test_headless_lifecycle import command, platform  # noqa: F401
from tests.helpers.client_platform_fakes import fixture_id
from tests.helpers.learning_turns import AgentTurns, asks, call, says
from tests.subsystem.agents.test_final_check import ASK, Streaming
from tests.subsystem.client_platform.test_quit_while_answering import _quit, _start_again

pytestmark = pytest.mark.subsystem

CONVERSATION = "conversation-a"
MODEL = "model:openai:gpt-5-mini"
FIRST, FINAL = "The page is up to date.", "The page is up to date. I corrected one phone number."


@pytest.fixture
def chat(platform, monkeypatch):  # noqa: F811
    """send(): a job of five steps, its closing, then a check that reads the page (it waits until ``go``) and answers."""
    from row_bot.providers import readiness

    reading, go = threading.Event(), threading.Event()
    kind = SimpleNamespace(asks=False)

    @tool
    def write_file(file_path: str) -> str:
        """Write a file."""
        return "Done."

    @tool
    def workspace_read_file(file_path: str) -> str:
        """Read a file."""
        reading.set()
        if kind.asks:
            interrupt({"tool": "workspace_read_file", "label": "Read", "description": "Read the page?"})
        else:
            assert go.wait(20)
        return "Times, phone number."

    model = Streaming(responses=[
        *(asks(call("write_file", f"w{index}", file_path=f"{index}.md")) for index in range(5)), says(FIRST),
        asks(call("workspace_read_file", "check", file_path="4.md")), says(FINAL), says("unused")])
    AgentTurns(monkeypatch, model, [write_file, workspace_read_file])
    ready = SimpleNamespace(ready=True, provider_id="openai", context_window=200_000)
    monkeypatch.setattr(readiness, "evaluate_runtime_readiness", lambda *_a, **_k: SimpleNamespace(
        agent=ready, chat=ready, selected_mode="agent", selection_reason="ready", timings={}))
    platform.stream_factory = platform.resume_factory = None

    def submit(name, text):
        from row_bot import threads

        revision = str(threads.get_thread_composer_context(CONVERSATION)["client_revision"])
        receipt = platform.execute(owner_id="fixture-owner", idempotency_key=fixture_id(f"{name}:key"), target=CONVERSATION,
                                   command=command("conversation.submit", name, {
                                       "submission_id": fixture_id(name), "text": text, "attachment_refs": [],
                                       "model_selection": {"provider_id": "openai", "model_ref": MODEL}}, revision))
        return platform.registry.get(receipt["execution_id"])

    def send():
        handle = submit("job", ASK)
        assert reading.wait(20), "the check runs"
        return handle

    def at_its_card():
        """The job, with its check waiting for the person's OK."""
        kind.asks = True
        handle = send()
        assert handle.producer_done.wait(20)
        assert platform.snapshot(CONVERSATION)["generation"]["status"] == "waiting_approval"
        return handle

    yield SimpleNamespace(send=send, submit=submit, at_its_card=at_its_card, go=go, model=model)
    go.set()


def _text(row) -> str:
    return "".join(str(block.get("text") or "") for block in row["blocks"])


def _rows(platform) -> list[dict]:  # noqa: F811
    return [row for row in platform.snapshot(CONVERSATION)["rows"] if row["role"] == "assistant"]


def test_the_first_answer_is_readable_while_it_is_checked_and_the_chat_ends_with_one_answer(platform, chat):  # noqa: F811
    from row_bot import threads

    handle = chat.send()
    during = _rows(platform)
    assert [row["first_answer"] for row in during if row.get("first_answer")] == [FIRST]
    assert FIRST not in "".join(map(_text, during)), "not as an answer: it may still change"

    chat.go.set()
    assert handle.producer_done.wait(20)

    after = _rows(platform)
    assert [_text(row) for row in after if _text(row)] == [FINAL]
    assert [row["first_answer"] for row in after if row.get("first_answer")] == [FIRST]
    # Whatever reads the saved chat for its replies finds the final one only.
    replies = [message for message in threads.get_latest_checkpoint_messages(CONVERSATION) if message.type == "ai"]
    assert [message.content for message in replies if message.content] == [FINAL]


@pytest.mark.parametrize("ends", ["stop", "quit"])
def test_a_check_cut_short_leaves_the_first_answer_as_the_answer(platform, chat, ends):  # noqa: F811
    handle = chat.send()
    if ends == "stop":
        platform.stop_conversation(CONVERSATION)
        chat.go.set()
        assert handle.producer_done.wait(20)
    else:
        threading.Timer(0.5, chat.go.set).start()
        _quit(platform)
        _start_again(platform)

    rows = _rows(platform)
    assert [_text(row) for row in rows if _text(row)] == [FIRST]
    assert not any(row.get("first_answer") for row in rows)


def test_stop_while_the_check_waits_at_its_card_leaves_the_first_answer(platform, chat):  # noqa: F811
    chat.at_its_card()
    platform.stop_conversation(CONVERSATION)

    rows = _rows(platform)
    assert [_text(row) for row in rows if _text(row)] == [FIRST]
    assert not any(row.get("first_answer") for row in rows)


def test_a_new_message_while_the_check_waits_at_its_card_keeps_the_first_answer_above_it(platform, chat):  # noqa: F811
    chat.at_its_card()
    chat.model.responses = [*chat.model.responses[:len(chat.model.seen)], says("You're welcome.")]

    assert chat.submit("next", "Thank you, that will do.").producer_done.wait(20)

    rows = _rows(platform)
    assert [_text(row) for row in rows if _text(row)] == [FIRST, "You're welcome."]
    assert not any(row.get("first_answer") for row in rows)


def test_a_check_that_broke_off_leaves_a_finished_turn(platform, chat, monkeypatch):  # noqa: F811
    """Not a failed one: nothing offers to resume it, and a workflow doesn't send its message again."""
    handle = chat.send()
    generate = type(chat.model)._generate

    def fails(self, messages, *args, **kwargs):
        if len(self.seen) == 7:
            raise RuntimeError("the connection was closed")
        return generate(self, messages, *args, **kwargs)

    monkeypatch.setattr(type(chat.model), "_generate", fails)
    chat.go.set()
    assert handle.producer_done.wait(20)

    assert [_text(row) for row in _rows(platform) if _text(row)] == [FIRST]
    assert platform.registry.get(handle.execution_id).view()["status"] == "completed"


def test_a_crash_during_the_check_leaves_the_first_answer_as_the_answer(platform, chat, monkeypatch):  # noqa: F811
    from row_bot import threads
    from row_bot.runtime import admissions

    handle = chat.send()
    saved = threads.checkpointer.get_tuple({"configurable": {"thread_id": CONVERSATION, "checkpoint_ns": ""}})
    monkeypatch.setattr(admissions, "_owner_alive", lambda _row: False)
    _start_again(platform)

    assert saved is not None
    assert [_text(row) for row in _rows(platform) if _text(row)] == [FIRST]
    chat.go.set()
    handle.producer_done.wait(20)


def test_an_answer_put_back_is_not_checked_again(platform):  # noqa: F811
    from langchain_core.messages import HumanMessage, ToolMessage

    from row_bot import final_check, threads

    steps = [message for index in range(5) for message in (
        asks(call("write_file", f"w{index}", file_path=f"{index}.md")),
        ToolMessage(id=f"r{index}", content="Done.", tool_call_id=f"w{index}"))]
    job = [HumanMessage(id="ask", content=ASK), *steps]
    assert final_check.may_close(job)
    threads.append_checkpoint_messages(CONVERSATION, [*job, final_check.fold(AIMessage(id="closing", content=FIRST))])

    assert threads.put_back_first_answer(CONVERSATION) == ("closing", FIRST)
    assert threads.put_back_first_answer(CONVERSATION) == ("", "")

    messages = threads.get_latest_checkpoint_messages(CONVERSATION)
    assert messages[-1].content == FIRST and not final_check.may_close(messages)
