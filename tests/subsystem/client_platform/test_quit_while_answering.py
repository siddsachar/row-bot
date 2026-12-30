"""Quitting Row-Bot while it answers leaves the note a crash leaves, with Resume, whatever words were there.

A normal quit recorded the turn as if the person had pressed Stop, so after the next start the question stood
alone. Real lifecycle, admission, checkpoint and projection owners; the model is a scripted stream, and in the
last test the real graph and model hook with a fake model.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.prebuilt import create_react_agent
from langgraph.types import Command
import pytest

from tests.contracts.client_platform.test_headless_lifecycle import command, platform, submit  # noqa: F401
from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream, StreamBarrier, fixture_id

pytestmark = pytest.mark.subsystem

CONVERSATION = "conversation-a"
SELECTION = {"provider_id": "fixture", "model_ref": "fixture/model"}


def _quit(platform) -> None:  # noqa: F811
    from row_bot.application.lifecycle import ApplicationLifecycle

    async def inspector() -> None:
        pass

    closing = ApplicationLifecycle(registry=platform.registry, recover=lambda _epoch: None, shutdown_inspector=inspector,
                                   close_live_content=lambda: None, close_voice=lambda: True, close_settings=lambda: True)
    assert asyncio.run(closing.shutdown(timeout=10))["status"] == "quiesced"


def _start_again(platform) -> None:  # noqa: F811
    """The next start: a new process's registry and projection over the saved records, and its recovery."""
    from row_bot.projection.conversation import ConversationProjection
    from row_bot.runtime import admissions
    from row_bot.runtime.executions import GenerationRuntimeRegistry

    platform.registry = GenerationRuntimeRegistry()
    platform.projection = ConversationProjection(platform.registry.server_epoch)
    admissions.recover(platform.registry.server_epoch)


def _text(row) -> str:
    return "".join(str(block.get("text") or "") for block in row["blocks"])


@pytest.mark.parametrize("words", ["", "Tides rise twice a day because"])
def test_a_quit_while_it_answers_leaves_the_note_and_resume(platform, words):  # noqa: F811
    barrier = StreamBarrier(release_on_cancel=True)
    submit(platform, ScriptedAgentStream(((*([("token", words)] if words else []), barrier))), "asked")
    assert barrier.entered.wait(10)

    _quit(platform)
    _start_again(platform)

    shown = platform.snapshot(CONVERSATION)
    assert (shown["generation"]["status"], shown["generation"]["can_stop"]) == ("interrupted", False)
    last = shown["rows"][-1]
    if words:
        assert last["role"] == "assistant" and _text(last).startswith(words)
    else:
        assert last["role"] == "user"


def test_a_turn_the_person_stopped_or_that_had_answered_asks_for_nothing_after_a_quit(platform):  # noqa: F811
    barrier = StreamBarrier(release_on_cancel=False)
    submit(platform, ScriptedAgentStream((barrier,)), "stopped-first")
    assert barrier.entered.wait(10)
    platform.stop_conversation(CONVERSATION)
    barrier.release.set()
    _quit(platform)
    _start_again(platform)
    assert platform.snapshot(CONVERSATION)["generation"] is None

    # Its answer was saved; only what a turn does after it was cut short.
    answer, wrap_up = fixture_id("whole-answer"), StreamBarrier(release_on_cancel=True)
    submit(platform, ScriptedAgentStream((
        CheckpointCommit((AIMessage(content="All of it.", id=answer),), answer), wrap_up)), "answered")
    assert wrap_up.entered.wait(10)
    _quit(platform)
    _start_again(platform)
    shown = platform.snapshot(CONVERSATION)
    assert shown["generation"] is None
    assert _text(shown["rows"][-1]) == "All of it."


class Recording(FakeMessagesListChatModel):
    """Answers in order and keeps each request it was sent."""

    requests: list = []

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.requests.append(list(messages))
        return super()._generate(messages, stop, run_manager, **kwargs)


# The quit comes while the request is prepared, or (what a person meets) once the model has it.
@pytest.mark.parametrize("asked", [False, True], ids=["preparing", "answering"])
@pytest.mark.parametrize("words", ["", "Tides rise twice a day because"])
def test_resume_after_a_quit_goes_on_from_the_words_it_had(platform, monkeypatch, words, asked):  # noqa: F811
    from row_bot import agent, threads

    monkeypatch.setattr(agent, "_collect_agent_preparation_inputs",
                        lambda state, config=None: SimpleNamespace(execution_budget=None, messages=state["messages"]))
    monkeypatch.setattr(agent, "_prepare_with_compaction", lambda inputs: SimpleNamespace(messages=inputs.messages))
    barrier = StreamBarrier(release_on_cancel=True)
    quitting = True

    def hook(state, config=None):
        prepared = {"llm_input_messages": agent._pre_model_trim(state, config)["llm_input_messages"]}
        if quitting and not asked:
            raise InterruptedError("the request was being prepared")
        return prepared

    class Quitting(Recording):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            if quitting:
                raise InterruptedError("the model was still answering")
            return super()._generate(messages, stop, run_manager, **kwargs)

    model = Quitting(responses=[AIMessage(content="the moon pulls the sea.", id="rest")], requests=[])
    graph = create_react_agent(model=agent._AgentModelCall(model, []), tools=[], state_schema=agent.RowBotAgentState,
                               checkpointer=threads.checkpointer, pre_model_hook=hook)

    def stream(text, enabled_tools, config, *, stop_event=None):
        submission = config["configurable"]["platform_submission_id"]
        try:
            for _ in graph.stream({"messages": [HumanMessage(content=text, id=submission)]}, config):
                pass
        except InterruptedError:
            pass
        if words:
            yield ("token", words)
        barrier.wait(stop_event)

    def resume(enabled_tools, config, approved, *, interrupt_ids=None, stop_event=None):
        yield from agent._stream_graph(graph, Command(resume=approved), config, stop_event=stop_event)

    def run(kind, label, payload):
        accepted = platform.execute(owner_id="fixture-owner", idempotency_key=fixture_id(label + ":key"),
                                    target=CONVERSATION, command=command(kind, label, payload))
        return platform.registry.get(accepted["execution_id"])

    platform.stream_factory, platform.resume_factory = stream, resume
    run("conversation.submit", "asked", {"submission_id": fixture_id("asked"), "text": "Why are there tides?",
                                         "attachment_refs": [], "model_selection": SELECTION})
    assert barrier.entered.wait(10)
    _quit(platform)
    _start_again(platform)
    quitting = False

    resumed = run("conversation.resume", "go-on", {"submission_id": fixture_id("go-on"), "model_selection": SELECTION})
    assert resumed.producer_done.wait(10)

    assert resumed.status == "completed"
    [request] = model.requests
    # A request never ends on the model's own words: several providers refuse that.
    assert request[-1].type == "human"
    assert (request[-1].content == agent.CUT_REPLY_NOTE) is bool(words)
    assert any(words in str(message.content) for message in request if message.type == "ai") is bool(words)
    shown = platform.snapshot(CONVERSATION)
    assert shown["generation"] is None or shown["generation"]["status"] == "completed"
    said = [_text(row) for row in shown["rows"] if row["role"] == "assistant"]
    assert said[-1] == "the moon pulls the sea." and len(said) == (2 if words else 1)
    assert not any("Row-Bot note" in text for text in map(_text, shown["rows"])), "the note is for the model only"
