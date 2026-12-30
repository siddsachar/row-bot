"""A reply that ends early keeps the words the person saw: in the open chat, in the saved one, and after a restart.

Real lifecycle, admission, checkpoint and projection owners over the real graph and model call; the provider is a server
on this computer or a model that streams what it is told.
"""
from __future__ import annotations

import threading
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_core.outputs import ChatGenerationChunk
from langchain_core.tools import tool
from langgraph.prebuilt import create_react_agent
from langgraph.types import Command

from row_bot.agent_budget import new_execution_budget
from tests.contracts.client_platform.test_headless_lifecycle import command, platform  # noqa: F401
from tests.helpers.client_platform_fakes import fixture_id
from tests.helpers.turn_workers import wait_until
from tests.subsystem.client_platform.test_quit_while_answering import SELECTION, _quit, _start_again, _text
from tests.subsystem.providers.test_replies_that_break_off import ROLE, _call, _finish, provider  # noqa: F401
from tests.subsystem.providers.test_replies_that_break_off import _text as _words

pytestmark = pytest.mark.subsystem

CONVERSATION = "conversation-a"
SAID = "Tides rise twice a day because the moon pulls"
CUT = "\n\n⏹️ *[Cut off]*"
ran: list[str] = []


@tool
def write_file(path: str = "") -> str:
    """Write one of the person's files."""
    ran.append(path)
    return "written"


class Streaming(FakeMessagesListChatModel):
    """Streams each script in turn (words, a message chunk, or an error to raise) and keeps every request."""

    scripts: list = []
    requests: list = []

    def bind_tools(self, tools, **kwargs):
        return self

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        self.requests.append(list(messages))
        for piece in self.scripts.pop(0):
            if isinstance(piece, BaseException):
                raise piece
            if callable(piece):
                piece()
                continue
            chunk = ChatGenerationChunk(message=piece if isinstance(piece, AIMessageChunk) else AIMessageChunk(content=piece))
            if run_manager:
                run_manager.on_llm_new_token(str(chunk.message.content), chunk=chunk)
            yield chunk


def _calls_a_tool(words: str = "") -> AIMessageChunk:
    return AIMessageChunk(content=words, tool_call_chunks=[
        {"name": "write_file", "args": '{"path": "a.txt"}', "id": "call-1", "index": 0}])


@pytest.fixture
def chat(platform, monkeypatch):  # noqa: F811
    """Sends to, and resumes, the real graph on a model given per chat."""
    from row_bot import agent, threads

    ran.clear()
    monkeypatch.setattr(agent, "_collect_agent_preparation_inputs", lambda state, config=None, **_: SimpleNamespace(
        execution_budget=None, messages=agent._normalize_provider_facing_messages(list(state["messages"]))))
    monkeypatch.setattr(agent, "_prepare_with_compaction", lambda inputs: SimpleNamespace(messages=inputs.messages))
    models: dict = {}

    def graph(model):
        return create_react_agent(model=agent._AgentModelCall(model, [write_file]), tools=[write_file],
                                  state_schema=agent.RowBotAgentState, checkpointer=threads.checkpointer,
                                  pre_model_hook=agent._pre_model_trim)

    def events(model, content, config, stop_event):
        yield from agent._stream_graph(graph(model), content, config, stop_event=stop_event)

    def stream(text, enabled_tools, config, *, stop_event=None):
        turn_id = config["configurable"]["platform_submission_id"]
        asked = {"messages": [HumanMessage(content=text, id=turn_id)], "execution_budget": new_execution_budget(turn_id)}
        yield from events(models["main"], asked, config, stop_event)

    def resume(enabled_tools, config, approved, *, interrupt_ids=None, stop_event=None):
        yield from events(models["main"], Command(resume=approved), config, stop_event)

    platform.stream_factory, platform.resume_factory = stream, resume

    def start(kind, label, **payload):
        accepted = platform.execute(
            owner_id="fixture-owner", idempotency_key=fixture_id(label + ":key"), target=CONVERSATION,
            command=command(kind, label, {"submission_id": fixture_id(label), "model_selection": SELECTION, **payload}))
        return platform.registry.get(accepted["execution_id"])

    def turn(kind, label, **payload):
        handle = start(kind, label, **payload)
        assert handle.producer_done.wait(20)
        return handle

    return SimpleNamespace(
        models=models, events=events, graph=graph,
        start=lambda label, text: start("conversation.submit", label, text=text, attachment_refs=[]),
        send=lambda label, text: turn("conversation.submit", label, text=text, attachment_refs=[]),
        again=lambda label, text: turn("conversation.submit", label, text=text, attachment_refs=[], retry=True),
        resume=lambda label: turn("conversation.resume", label),
        shown=lambda: [(row["role"], _text(row)) for row in platform.snapshot(CONVERSATION)["rows"]],
        saved=lambda: threads.get_latest_checkpoint_messages(CONVERSATION))


def _model(*scripts) -> Streaming:
    return Streaming(responses=[AIMessage(content="unused")], scripts=[list(script) for script in scripts], requests=[])


ENDINGS = {
    "an error in the stream": [_words(SAID), {"error": {"code": 503, "message": "Service unavailable"}}],
    "half a tool call, then an error": [_words(SAID), _call('{"path": "a.t'), {"error": {"code": 503, "message": "Gone"}}],
    "the content filter": [_words(SAID), _finish("content_filter")],
    "the connection is lost": httpx.RemoteProtocolError("peer closed connection without sending complete message body"),
    "it takes too long": httpx.ReadTimeout("The read operation timed out"),
}


@pytest.mark.parametrize("ending", ENDINGS.values(), ids=ENDINGS)
def test_what_was_shown_stays_in_the_chat_and_after_a_restart(platform, chat, provider, ending):  # noqa: F811
    if isinstance(ending, list):
        provider.answers.append([ROLE, *ending, "data: [DONE]"])
        chat.models["main"] = provider()
    else:
        chat.models["main"] = _model([SAID, ending])

    handle = chat.send("asked", "Why are there tides?")

    assert handle.status == "interrupted"
    want = [("user", "Why are there tides?"), ("assistant", SAID + CUT)]
    assert chat.shown() == want
    assert platform.snapshot(CONVERSATION)["generation"]["failure_reason"]
    _start_again(platform)
    assert chat.shown() == want
    restored = platform.snapshot(CONVERSATION)["generation"]
    assert restored["status"] == "interrupted" and restored["failure_reason"] == handle.failure_reason
    assert not ran and not any(getattr(message, "tool_calls", None) for message in chat.saved())


def test_resume_goes_on_from_the_kept_words_even_when_it_is_cut_again(platform, chat):  # noqa: F811
    from row_bot import agent

    lost = httpx.ReadError("connection reset")
    chat.models["main"] = model = _model([SAID, lost], [" the sea", lost], [" towards it."])
    chat.send("asked", "Why are there tides?")
    assert chat.resume("again").status == "interrupted"
    assert chat.resume("once-more").status == "completed"

    assert chat.shown() == [("user", "Why are there tides?"), ("assistant", SAID + CUT), ("assistant", " the sea" + CUT),
                            ("assistant", " towards it.")]
    for request, parts in zip(model.requests[1:], ([SAID], [SAID, " the sea"])):
        assert request[-1].type == "human" and request[-1].content == agent.CUT_REPLY_NOTE
        assert [message.content for message in request if message.type == "ai"] == [part + CUT for part in parts]


def test_words_after_a_tool_step_stay_with_the_step_and_its_result(platform, chat):  # noqa: F811
    chat.models["main"] = model = _model([_calls_a_tool("Writing it.")], ["It is written and", ConnectionError("reset")],
                                         ["Yes."])
    chat.send("asked", "Write the file.")

    assert ran == ["a.txt"]
    assert [message.type for message in chat.saved() if message.type != "human"] == ["ai", "tool", "ai"]
    assert [text for role, text in chat.shown() if role == "assistant"] == ["Writing it.", "It is written and" + CUT]
    assert chat.send("next", "Is it done?").status == "completed"
    request = model.requests[-1]
    called = [call["id"] for message in request for call in getattr(message, "tool_calls", None) or []]
    assert called == [message.tool_call_id for message in request if message.type == "tool"] == ["call-1"]
    assert sum("It is written and" in str(message.content) for message in request) == 1


@pytest.mark.parametrize("way_on", ["resume", "next message"])
def test_words_the_provider_refused_stay_on_the_screen_and_go_to_no_model(platform, chat, way_on):  # noqa: F811
    refused = AIMessageChunk(content="", response_metadata={"finish_reason": "content_filter"})
    chat.models["main"] = model = _model([SAID, refused], ["Here is another way to say it."])
    chat.send("asked", "Why are there tides?")
    from row_bot import coordinated_chats
    assert SAID not in str(coordinated_chats._messages(CONVERSATION)), "nor to another chat's"

    done = chat.resume("go-on") if way_on == "resume" else chat.send("next", "Say it simply.")

    assert done.status == "completed"
    assert SAID not in str(model.requests[-1]) and "Why are there tides?" in str(model.requests[-1])
    assert model.requests[-1][-1].type == "human"
    assert [text for role, text in chat.shown() if role == "assistant"] == [
        SAID + CUT, "Here is another way to say it."]


@pytest.mark.parametrize("how", ["stop", "quit"])
def test_a_stop_or_a_quit_keeps_the_words(platform, chat, how):  # noqa: F811
    talking, go_on = threading.Event(), threading.Event()
    chat.models["main"] = _model([SAID, lambda: (talking.set(), go_on.wait(20)), " and more"])
    handle = chat.start("asked", "Why are there tides?")
    assert talking.wait(20)
    assert wait_until(lambda: any(SAID in text for _, text in chat.shown()))  # The person sees them.
    if how == "stop":
        platform.stop_conversation(CONVERSATION)
        go_on.set()
    else:
        threading.Timer(0.2, go_on.set).start()
        _quit(platform)
    assert handle.producer_done.wait(20)
    _start_again(platform)

    [(_, text)] = [row for row in chat.shown() if row[0] == "assistant"]
    assert text.startswith(SAID) and text.endswith("*[Stopped]*" if how == "stop" else "*[Cut off]*")


@pytest.mark.parametrize("backup_fails", [False, True])
def test_the_main_models_words_stay_above_the_backups(platform, chat, monkeypatch, backup_fails):  # noqa: F811
    from row_bot.providers import backup

    monkeypatch.setattr(backup, "plan", lambda config: backup.Plan("fixture/model", "fixture/other"))
    main = _model([SAID, ConnectionError("reset")])
    other = _model(["The sea follows", ConnectionError("reset")] if backup_fails else ["The moon's pull."])

    def stream(text, enabled_tools, config, *, stop_event=None):
        turn_id = config["configurable"]["platform_submission_id"]
        asked = {"messages": [HumanMessage(content=text, id=turn_id)], "execution_budget": new_execution_budget(turn_id)}

        def handed_over(handed):
            [told] = handed["configurable"]["thread_event_messages"]
            message = HumanMessage(content=told["content"], id="handed", additional_kwargs={"row_bot_ui": told["row_bot_ui"]})
            return chat.events(other, {"messages": [message]}, handed, stop_event)

        yield from backup.stream(lambda: chat.events(main, asked, config, stop_event), handed_over, config, text,
                                 stop_event=stop_event)

    platform.stream_factory = stream
    handle = chat.send("asked", "Why are there tides?")

    assert handle.status == ("interrupted" if backup_fails else "completed")
    said = [text for role, text in chat.shown() if role == "assistant"]
    assert said == [SAID + CUT, "The sea follows" + CUT if backup_fails else "The moon's pull."]
    assert [message.type for message in other.requests[0]] == ["human", "ai", "human"]
    _start_again(platform)
    assert [text for role, text in chat.shown() if role == "assistant"] == said


def test_a_model_without_steps_hands_over_with_its_words_kept(platform, chat):  # noqa: F811
    """Chat Only names one segment for the whole turn, so the backup's answer is bound to the main model's."""
    from row_bot import threads

    seen: list = []

    def stream(text, enabled_tools, config, *, stop_event=None):
        yield ("token", SAID)
        yield ("backup_model", {"note": "gone", "reason": "", "model_ref": "fixture/other"})
        yield ("token", "The moon's pull.")
        threads.append_checkpoint_messages(CONVERSATION, [AIMessage(content="The moon's pull.", id="backup-answer")])
        yield ("output_binding", {"native_message_id": "backup-answer",
                                  "segment_id": config["configurable"]["platform_segment_id"],
                                  "checkpoint_revision": threads.get_latest_checkpoint_revision(CONVERSATION)})
        seen.extend(chat.shown())
        yield ("done", "The moon's pull.")

    platform.stream_factory = stream
    assert chat.send("asked", "Why are there tides?").status == "completed"

    want = [("user", "Why are there tides?"), ("assistant", SAID + CUT), ("assistant", "The moon's pull.")]
    assert seen == want, "never the answer twice while the turn ends"
    assert chat.shown() == want
