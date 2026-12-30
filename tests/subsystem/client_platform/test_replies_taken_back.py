"""A reply Claude's own rules stopped is taken back: off the screen, saved nowhere, and its turn goes to no model again.

Anthropic asks for both ("Streaming refusals"): while a refused turn stays in the history, later requests keep being
refused. Real lifecycle, admission, checkpoint and projection owners over the real graph, model call and request.
"""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage

from tests.contracts.client_platform.test_headless_lifecycle import platform  # noqa: F401
from tests.helpers.turn_workers import join_turn_workers
from tests.subsystem.client_platform.test_quit_while_answering import _start_again
from tests.subsystem.client_platform.test_replies_cut_short import (  # noqa: F401
    CONVERSATION, SAID, _calls_a_tool, _model, chat, ran)

pytestmark = pytest.mark.subsystem

ASKED = "Why are there tides?"
TAKEN_BACK = ("assistant", "⏹️ *[Taken back]*")


def _refusal(why: str | None = None, *calls: dict) -> AIMessageChunk:
    details = {"type": "refusal", "category": "bio" if why else None, "explanation": why}
    return AIMessageChunk(content="", tool_call_chunks=list(calls), response_metadata={
        "stop_reason": "refusal", "stop_details": details})


@pytest.fixture
def real_requests(chat, monkeypatch):  # noqa: F811
    """What a model is sent is what the agent collects from the saved chat."""
    from row_bot import agent

    def collect(state, config=None, **_):
        found = agent._collect_agent_complete_input(state)
        return SimpleNamespace(execution_budget=found["execution_budget"], messages=found["llm_input_messages"])

    monkeypatch.setattr(agent, "_collect_agent_preparation_inputs", collect)
    return chat


def _saved_anywhere(folder, words: str) -> list[str]:
    return [path.name for path in folder.rglob("*") if path.is_file() and words.encode() in path.read_bytes()]


def test_the_words_go_at_once_and_stay_gone_after_a_restart(platform, chat, tmp_path):  # noqa: F811
    chat.models["main"] = _model([SAID, _refusal("Asks for  something unsafe")])

    handle = chat.send("asked", ASKED)

    want = [("user", ASKED), TAKEN_BACK]
    assert handle.status == "interrupted" and chat.shown() == want
    turn = platform.snapshot(CONVERSATION)["generation"]
    assert turn["withdrawn"] is True
    assert turn["failure_reason"].startswith("Claude stopped this reply under its usage rules and took it back. "
                                             "Its reason: Asks for something unsafe. ")
    assert _saved_anywhere(tmp_path, ASKED) and not _saved_anywhere(tmp_path, SAID)
    _start_again(platform)
    assert chat.shown() == want
    restored = platform.snapshot(CONVERSATION)["generation"]
    assert (restored["withdrawn"], restored["failure_reason"]) == (True, turn["failure_reason"])


def test_the_question_goes_to_no_model_again_and_there_is_nothing_to_resume(platform, real_requests):  # noqa: F811
    from row_bot.agent_context import load_parent_context
    from row_bot.application.client_platform import ClientPlatformError

    chat = real_requests  # noqa: F811
    chat.models["main"] = model = _model(["Hello."], [SAID, _refusal()], ["It's Tuesday."], ["You're welcome."])
    chat.send("first", "Hi there")
    chat.send("asked", ASKED)
    with pytest.raises(ClientPlatformError, match="reply_withdrawn"):
        chat.resume("go-on")

    assert chat.send("next", "What day is it?").status == "completed"
    assert chat.send("last", "Thanks").status == "completed"

    for request in model.requests[2:]:
        assert ASKED not in str(request) and SAID not in str(request) and "Row-Bot note" not in str(request)
        assert "Hi there" in str(request) and "What day is it?" in str(request)
    assert ("user", ASKED) in chat.shown(), "the question is the person's: the chat keeps it"
    told = load_parent_context(CONVERSATION)
    assert ASKED not in told["full"] and "What day is it?" in told["full"], "nor to an agent it starts"


def test_steps_that_ran_stay_and_the_model_is_told_once_what_ran(platform, real_requests):  # noqa: F811
    chat = real_requests  # noqa: F811
    call = {"name": "write_file", "args": '{"path": "b.txt"}', "id": "call-2", "index": 0}
    chat.models["main"] = model = _model([_calls_a_tool("Writing it.")], [SAID, _refusal(None, call)], ["Done."])

    chat.send("asked", "Write the file.")

    assert ran == ["a.txt"], "no call of the refused message runs"
    assert chat.shown()[-1] == TAKEN_BACK and ("assistant", "Writing it.") in chat.shown()
    assert chat.send("next", "Is it there?").status == "completed"
    request = model.requests[-1]
    assert "Write the file." not in str(request) and "a.txt" not in str(request)
    notes = [str(message.content) for message in request if "Row-Bot note" in str(message.content)]
    assert len(notes) == 1 and "These tools had already run for it: write_file." in notes[0]
    assert "Is it there?" in str(request[-1].content)


def test_a_call_sent_back_as_invalid_is_not_told_as_one_that_ran(platform):  # noqa: F811
    from row_bot import agent, threads, turn_context
    from row_bot.providers.tool_protocol import VALIDATION_RETRY_MARKER

    call = {"name": "write_file", "args": {}, "id": "bad", "type": "tool_call"}
    threads.append_checkpoint_messages(CONVERSATION, [
        HumanMessage(ASKED, id="asked"), AIMessage(content="", tool_calls=[call]),
        ToolMessage(f"<!--{VALIDATION_RETRY_MARKER}-->", tool_call_id="bad", name="write_file")])

    agent._leave_declined_turn_out({"configurable": {"thread_id": CONVERSATION, "platform_submission_id": "asked"}})

    saved = threads.get_latest_checkpoint_messages(CONVERSATION)
    assert turn_context.is_declined(saved[-1])
    assert not any(message.content for message in turn_context.without_declined(saved))


def test_try_again_asks_another_model_the_same_question(platform, real_requests):  # noqa: F811
    chat = real_requests  # noqa: F811
    chat.models["main"] = _model([SAID, _refusal()])
    chat.send("asked", ASKED)
    chat.models["main"] = other = _model(["The moon's pull."])

    assert chat.again("once-more", ASKED).status == "completed"

    assert ASKED in str(other.requests[0])
    assert chat.shown() == [("user", ASKED), ("assistant", "The moon's pull.")]


def test_no_other_part_of_row_bot_reads_the_words(platform, chat, monkeypatch):  # noqa: F811
    from row_bot import coordinated_chats, linked_conversations, memory_extraction, workflow_turns
    from row_bot.application import conversation_naming
    from row_bot.proactive.sources import ChatSource

    told: list = []
    monkeypatch.setattr(workflow_turns, "after_turn", lambda *_args, **said: told.append(said))
    monkeypatch.setattr(conversation_naming, "_ask", lambda *asked: told.append(asked) or "A title")
    chat.models["main"] = _model(["Hello."], [SAID, _refusal()], ["It's Tuesday."])

    chat.send("first", "Hi there")
    chat.send("asked", ASKED)
    assert coordinated_chats.last_reply(CONVERSATION) == "", "a chat that asked it gets no older answer instead"
    chat.send("next", "What day is it?")

    assert len(told) >= 3 and SAID not in str(told)
    said = ["Hi there", "Hello.", "What day is it?", "It's Tuesday."]
    assert [entry["content"] for entry in memory_extraction._get_thread_messages(CONVERSATION)] == said
    assert [text for _who, text in coordinated_chats._messages(CONVERSATION, to_a_model=True)] == said
    for told_to_a_model in (coordinated_chats.read(platform, CONVERSATION, "Tides", 9, private=False, own=True),
                            linked_conversations._context_of(CONVERSATION), str(ChatSource().lines(CONVERSATION))):
        assert "What day is it?" in told_to_a_model
        assert ASKED not in told_to_a_model and SAID not in told_to_a_model


def test_a_chat_that_began_with_a_refused_question_keeps_its_first_words_as_its_name(platform, chat, monkeypatch):  # noqa: F811
    from row_bot.application import conversation_naming

    named: list = []
    monkeypatch.setattr(conversation_naming, "_automatic", lambda _chat: True)
    monkeypatch.setattr(conversation_naming, "_smart_name", lambda *asked, **_: named.append(asked))
    chat.models["main"] = _model([SAID, _refusal()], ["It's Tuesday."])

    chat.send("asked", ASKED)
    assert chat.send("next", "What day is it?").status == "completed"

    assert not join_turn_workers(set(), 10)
    assert named == [] and CONVERSATION not in conversation_naming._AWAITING_REPLY


def test_a_summary_tells_nothing_of_the_turn_and_goes_on_after_it():
    from row_bot import agent, turn_context
    from tests.subsystem.agents.test_context_compaction import _inputs, _structured_summary

    declined = AIMessage(content="", id="back", additional_kwargs={turn_context.DECLINED_KEY: {"from": "q2", "ran": {}}})
    chat = [HumanMessage("first", id="q1"), AIMessage("one", id="a1"), HumanMessage(ASKED, id="q2"), declined,
            HumanMessage("third", id="q3"), AIMessage("three", id="a3")]
    inputs = _inputs(chat)
    sent = [message for message in turn_context.without_declined(chat) if message.content]
    asked: list[str] = []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(agent, "_invoke_compaction_model", lambda _inputs, *, transcript, **_: asked.append(transcript)
                      or _structured_summary())
        agent._summarize_aged_range(inputs, previous_state=None, boundary=4, compactable_tokens=3_000)

    assert "first" in asked[0] and ASKED not in asked[0]
    assert [message.content for message in sent] == ["first", "one", "third", "three"]
    # A summary that covers the first turn only: what is kept starts at the third, for the second isn't sent.
    assert agent._summary_splice_start(inputs, sent, 2) == 2


def test_a_chat_only_reply_is_taken_back_too(tmp_path, monkeypatch):
    import row_bot.agent as agent
    import row_bot.providers.readiness as readiness
    import row_bot.threads as threads
    from row_bot.learning import capture
    from tests.subsystem.providers.test_chat_only_runtime import _chat_ready_result

    kept: list = [HumanMessage(ASKED, id="asked")]
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / ".row-bot"))
    monkeypatch.setattr(agent, "_chat_only_llm", lambda label: _model([SAID, _refusal()]))
    monkeypatch.setattr(readiness, "evaluate_chat_readiness", lambda model_label: _chat_ready_result())
    monkeypatch.setattr(threads, "get_latest_checkpoint_messages", lambda thread_id: list(kept))
    monkeypatch.setattr(threads, "append_checkpoint_messages", lambda thread_id, new, **_: kept.extend(new) or True)
    learned: list = []
    monkeypatch.setattr(agent.learning, "is_enabled", lambda: True)
    monkeypatch.setattr(capture, "begin_turn", lambda **_: SimpleNamespace())
    monkeypatch.setattr(capture, "end_turn", lambda *a, **k: None)
    monkeypatch.setattr(capture, "model_call", lambda turn, **said: learned.append(said))

    events = list(agent.stream_chat_only(ASKED, {"configurable": {
        "thread_id": "chat-only", "platform_submission_id": "asked",
        "model_override": "model:custom_openai_lab:local-chat"}}))

    assert events[-2][0] == "provider_refusal" and events[-2][1]["code"] == "reply_withdrawn"
    assert events[-1][0] == "error" and not any(kind == "done" for kind, _ in events)
    assert len(learned) == 1 and learned[0]["response"] is None and SAID not in str(learned)
    sent = agent._build_chat_only_messages("chat-only", "What day is it?", context_window=32768)
    assert [str(message.content) for message in sent[1:]] == ["What day is it?"]


def test_learning_keeps_the_request_but_none_of_the_words(chat, monkeypatch):  # noqa: F811
    from row_bot import agent
    from row_bot.learning import capture

    learned: list = []
    monkeypatch.setattr(agent.learning, "is_enabled", lambda: True)
    monkeypatch.setattr(capture, "model_call", lambda turn, **said: learned.append(said))
    model = _model([SAID, _refusal()])
    token = agent._current_learning_turn_var.set(SimpleNamespace())
    try:
        events = list(chat.events(model, {"messages": [HumanMessage(ASKED)]}, {"configurable": {
            "thread_id": CONVERSATION, "generation_id": "learned"}}, None))
    finally:
        agent._current_learning_turn_var.reset(token)

    assert [kind for kind, _ in events][-2:] == ["provider_refusal", "error"]
    assert len(learned) == 1 and learned[0]["error"] is not None and SAID not in str(learned)


def test_a_run_in_the_background_leaves_the_turn_out_too(platform, chat, monkeypatch):  # noqa: F811
    from row_bot import agent, turn_context

    model = _model()
    model.responses = [AIMessage(content=SAID, response_metadata={"stop_reason": "refusal"})]
    monkeypatch.setattr(agent, "get_agent_graph", lambda *_args, **_kwargs: chat.graph(model))

    said = agent.invoke_agent(ASKED, [], {"configurable": {
        "thread_id": CONVERSATION, "model_override": "model:fixture:fixture/model"}}, stop_event=threading.Event())

    assert "Claude stopped this reply under its usage rules" in said and SAID not in said
    saved = chat.saved()
    assert ASKED in str(saved[0].content) and SAID not in str(saved)
    assert not any(message.content for message in turn_context.without_declined(saved))


@pytest.mark.parametrize("code", ["reply_withdrawn", "reply_filtered"])
def test_a_chat_app_gets_the_notice_and_none_of_the_words_taken_back(code):
    from row_bot.channels.agent_output import take_back_if_withdrawn

    parts = ["Half ", "an answer"]
    take_back_if_withdrawn(parts, {"code": code, "message": "why"})

    assert parts == ([] if code == "reply_withdrawn" else ["Half ", "an answer"])
