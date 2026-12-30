"""Conversations name themselves (B230).

The first message names a conversation at once from its first words; after the
first reply a background call asks the conversation's own model for a title.
Real admission, checkpoint and thread owners; the agent stream and the title
model are scripted, so nothing calls a provider.
"""
from __future__ import annotations

import threading

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
import pytest

from row_bot.application.conversation_naming import _ask as title_call
from tests.contracts.client_platform.test_headless_lifecycle import command, platform  # noqa: F401
from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream, StreamBarrier, fixture_id

pytestmark = pytest.mark.subsystem

CONVERSATION = "conversation-a"
MODEL = {"provider_id": "fixture", "model_ref": "fixture/model"}
FIRST = "Please help me plan a relaxed three day walking trip along the coast of Cornwall in May"
FIRST_WORDS = "Please help me plan a relaxed three day walking trip along"


class TitleModel:
    """The conversation's model, scripted: records each title request and answers it."""

    def __init__(self) -> None:
        self.answer = '**Title:** "Cornwall Coast Walking Trip."'
        self.error: Exception | None = None
        self.gate: threading.Event | None = None
        self.capabilities = None
        self.on_call = None
        self.requests: list[dict] = []
        self.entered = threading.Event()

    def get_llm_for(self, label, num_ctx=None, *, reasoning_plan=None):
        return _Request(self, {"model": label, "plan": reasoning_plan, "bound": {}})


class _Request:
    def __init__(self, owner: TitleModel, request: dict) -> None:
        self.owner = owner
        self.request = request

    def bind(self, **kwargs):
        return _Request(self.owner, {**self.request, "bound": {**self.request["bound"], **kwargs}})

    def invoke(self, messages, *args, **kwargs):
        owner = self.owner
        owner.requests.append({**self.request, "messages": list(messages)})
        if owner.on_call is not None:
            owner.on_call()
        owner.entered.set()
        if owner.gate is not None and not owner.gate.wait(10):
            raise TimeoutError("Synthetic title gate was not released")
        if owner.error is not None:
            raise owner.error
        return AIMessage(content=owner.answer)


@pytest.fixture
def naming(platform, monkeypatch):  # noqa: F811
    from row_bot import models
    from row_bot.application import conversation_naming
    from row_bot.providers import reasoning

    model = TitleModel()
    monkeypatch.setattr(conversation_naming, "_ask", title_call)  # tests elsewhere have no title call
    monkeypatch.setattr(models, "get_llm_for", model.get_llm_for)
    monkeypatch.setattr(reasoning, "resolve_reasoning_capabilities_for_ref", lambda ref: model.capabilities)
    yield model
    if model.gate is not None:
        model.gate.set()
    settle()


def reply(label: str, *before):
    native_id = fixture_id(label + ":assistant")
    return (*before, ("token", label), CheckpointCommit((AIMessage(content=label, id=native_id),), native_id),
            ("done", label))


def submit(platform, fake: ScriptedAgentStream, label: str, text: str = FIRST) -> dict:  # noqa: F811
    platform.stream_factory = fake.stream
    platform.resume_factory = fake.resume
    revision = platform.get_conversation(CONVERSATION)["revision"]
    return platform.execute(owner_id="fixture-owner", idempotency_key=fixture_id(label + ":key"),
                            target=CONVERSATION, command=command("conversation.submit", label, {
                                "submission_id": fixture_id(label), "text": text, "attachment_refs": [],
                                "model_selection": MODEL}, revision))


def rename(platform, label: str, title: str) -> None:  # noqa: F811
    revision = platform.get_conversation(CONVERSATION)["revision"]
    platform.execute(owner_id="fixture-owner", idempotency_key=fixture_id(label + ":key"), target=CONVERSATION,
                     command=command("conversation.rename", label, {"title": title}, revision))


def settle(platform=None, receipt: dict | None = None) -> None:  # noqa: F811
    """Wait for a turn's worker, then for the naming it started and the change it announced."""
    if receipt is not None:
        assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
    for name in ("row-bot-conversation", "conversation-naming", "conversation-changed"):
        for thread in [thread for thread in threading.enumerate() if thread.name == name]:
            thread.join(10)


def title(platform) -> str:  # noqa: F811
    return platform.get_conversation(CONVERSATION)["title"]


def test_first_message_names_at_once_and_the_first_reply_brings_a_smart_name(platform, naming):
    barrier = StreamBarrier()
    fake = ScriptedAgentStream(reply("Here is a gentle plan for three days.", barrier), reply("Second answer"))
    streaming: list[bool] = []
    naming.on_call = lambda: streaming.append(bool(platform.registry.active(CONVERSATION)))
    receipt = submit(platform, fake, "first")
    assert barrier.entered.wait(10)
    assert title(platform) == FIRST_WORDS, "the first words name it while the answer streams"
    assert naming.requests == [], "no title is asked while the answer streams"
    barrier.release.set()
    settle(platform, receipt)
    assert title(platform) == "Cornwall Coast Walking Trip"
    assert streaming == [False], "the title call starts only once the turn is over"
    settle(platform, submit(platform, fake, "second", "And what should I pack?"))
    assert title(platform) == "Cornwall Coast Walking Trip", "only the first message names a conversation"
    assert len(naming.requests) == 1, "one title call per conversation"


def test_the_smart_name_tells_open_pages_through_the_change_event(platform, naming):
    naming.gate = threading.Event()
    submit(platform, ScriptedAgentStream(reply("A plan.")), "first")
    assert naming.entered.wait(10), "the title call starts once the turn has finished"
    cursor = platform.events_since(CONVERSATION)["cursor"]
    naming.gate.set()
    settle()
    assert title(platform) == "Cornwall Coast Walking Trip"
    events = platform.events_since(CONVERSATION, cursor)["events"]
    assert "transcript.checkpoint" in [event["type"] for event in events]


@pytest.mark.parametrize(("capabilities", "selection", "temperature"), [
    ({"supported_efforts": ("low", "high"), "default_effort": "high", "can_disable": True},
     {"kind": "off"}, 0.2),
    ({"supported_efforts": ("high", "minimal", "low")},
     {"kind": "effort", "effort": "minimal"}, None),
])
def test_the_title_request_is_capped_and_goes_to_the_conversations_own_model(
        platform, naming, capabilities, selection, temperature):
    from row_bot.providers.reasoning import ReasoningCapabilities

    naming.capabilities = ReasoningCapabilities(**capabilities)
    message = "m" * 1400 + " " + "x" * 600
    answer = "r" * 450 + " " + "y" * 450
    settle(platform, submit(platform, ScriptedAgentStream(reply(answer)), "first", message))
    [request] = naming.requests
    assert request["model"] == "model:fixture:fixture/model"
    assert request["plan"].selection.to_json() == selection
    assert request["bound"]["max_tokens"] == 24
    assert request["bound"].get("temperature") == temperature
    assert "tools" not in request["bound"]
    system, human = request["messages"]
    assert isinstance(system, SystemMessage) and isinstance(human, HumanMessage)
    assert "\n" not in system.content, "a one-line instruction"
    assert message[:1500] in human.content and message[:1501] not in human.content
    assert answer[:500] in human.content and answer[:501] not in human.content


@pytest.mark.parametrize("owner", ["person", "workflow", "agent"])
def test_names_the_person_gave_workflow_runs_and_agents_threads_are_never_changed(
        platform, naming, monkeypatch, owner):
    from row_bot import agent_runs, threads

    if owner == "person":
        rename(platform, "manual", "My own name")
    elif owner == "workflow":
        monkeypatch.setattr(threads, "get_workflow_thread_ids", lambda: {CONVERSATION})
    else:
        agent_runs.create_agent_run(parent_thread_id="conversation-b", thread_id=CONVERSATION)
    before = title(platform)
    settle(platform, submit(platform, ScriptedAgentStream(reply("An answer.")), "first"))
    assert title(platform) == before
    assert naming.requests == []


def test_a_rename_during_the_title_call_wins(platform, naming):
    naming.on_call = lambda: rename(platform, "meanwhile", "Named meanwhile")
    settle(platform, submit(platform, ScriptedAgentStream(reply("An answer.")), "first"))
    assert len(naming.requests) == 1
    assert title(platform) == "Named meanwhile"


@pytest.mark.parametrize("outcome", ["error", "empty", "timeout"])
def test_a_failed_empty_or_slow_title_keeps_the_first_words(platform, naming, monkeypatch, outcome):
    from row_bot.application import conversation_naming

    if outcome == "error":
        naming.error = RuntimeError("Synthetic provider failure")
    elif outcome == "empty":
        naming.answer = '"."'
    else:
        naming.gate = threading.Event()
        monkeypatch.setattr(conversation_naming, "TITLE_TIMEOUT_SECONDS", 0.2)
    settle(platform, submit(platform, ScriptedAgentStream(reply("An answer.")), "first"))
    assert title(platform) == FIRST_WORDS
    if outcome == "timeout":
        naming.gate.set()
        for thread in [thread for thread in threading.enumerate() if thread.name == "conversation-title"]:
            thread.join(10)
        assert title(platform) == FIRST_WORDS, "an answer after the timeout is dropped"
    assert len(naming.requests) == 1, "one attempt"


def test_a_hanging_title_model_never_delays_or_blocks_the_conversation(platform, naming):
    naming.gate = threading.Event()
    fake = ScriptedAgentStream(reply("First answer."), reply("Second answer."))
    first = submit(platform, fake, "first")
    assert platform.registry.get(first["execution_id"]).producer_done.wait(10)
    assert naming.entered.wait(10)
    second = submit(platform, fake, "second", "Another question")
    assert platform.registry.get(second["execution_id"]).producer_done.wait(10)
    assert platform.registry.get(second["execution_id"]).view()["status"] == "completed"
    assert not naming.gate.is_set(), "both turns finished while the title call still hung"
    assert title(platform) == FIRST_WORDS
    naming.gate.set()
    settle()
    assert title(platform) == "Cornwall Coast Walking Trip"
    assert len(naming.requests) == 1


def test_the_title_call_is_counted_as_a_title_for_its_conversation(platform, naming, tmp_path, monkeypatch):
    import sqlite3
    from contextlib import closing

    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.outputs import ChatGeneration, ChatResult

    from row_bot.application import conversation_naming
    from row_bot.providers.usage_ledger import attach_usage_ledger

    class TitleChatModel(BaseChatModel):
        @property
        def _llm_type(self):
            return "title-fixture"

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            message = AIMessage(content="Cornwall Coast Walking Trip",
                                usage_metadata={"input_tokens": 90, "output_tokens": 6, "total_tokens": 96})
            return ChatResult(generations=[ChatGeneration(message=message)])

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "ledger"))
    model = attach_usage_ledger(TitleChatModel(), provider_id="fixture", model_name="fixture-model")
    monkeypatch.setattr(conversation_naming, "_title_model", lambda model_ref: model)
    changed: list[str] = []

    conversation_naming._smart_name(
        type("Service", (), {"conversation_changed": lambda self, cid: changed.append(cid)})(),
        CONVERSATION, FIRST, "An answer.", "fixture/model",
    )

    assert title(platform) == "Cornwall Coast Walking Trip"
    with closing(sqlite3.connect(tmp_path / "ledger" / "usage.db")) as connection:
        rows = connection.execute("SELECT purpose, thread_id, input_tokens, output_tokens FROM model_usage").fetchall()
    assert rows == [("title", CONVERSATION, 90, 6)]


@pytest.mark.parametrize(("text", "expected"), [
    ("1. Plan\n1. Draft\n1. Review", "Plan Draft Review"),
    ("## Release notes\n- [x] Fix the menu\n* Ship it", "Release notes Fix the menu Ship it"),
    ("```python\nprint('hi')\n```\n> Why does this print?", "print('hi') Why does this print?"),
    ("2026 was a good year", "2026 was a good year"),
    # Inside a line too (A10): the words stay, the markers go.
    ("**Plan** my trip to ~~Paris~~ Rome", "Plan my trip to Paris Rome"),
    ("Fix `app.py` so the [tests](https://example.test/ci) pass", "Fix app.py so the tests pass"),
    # The marks go before the cut, single ones too (U24)…
    ("**Bold plan** for `May` with the family and all of the neighbours who come",
     "Bold plan for May with the family and all of the neighbours"),
    ("Please plan a relaxed walking trip along the coast of **Cornwall in May**",
     "Please plan a relaxed walking trip along the coast of"),
    ("**Plan** my *garden* with `beans`", "Plan my garden with beans"),
    ("***Very*** _important_: a *plan with **beds** inside*", "Very important: a plan with beds inside"),
    # …but a mark that is part of a name, a sum or a pattern stays.
    ("Rename snake_case and other_name_ in __init__.py", "Rename snake_case and other_name_ in __init__.py"),
    ("What is 2*3 and 4*5, or 2**3 and 4**5?", "What is 2*3 and 4*5, or 2**3 and 4**5?"),
    ("Delete *.tmp,*.log in src/*/old/*", "Delete *.tmp,*.log in src/*/old/*"),
    ("Why does `a*b*c` call `__init__`?", "Why does a*b*c call __init__?"),
    ("Rename my_file_name and work out 2*3*4", "Rename my_file_name and work out 2*3*4"),
])
def test_the_first_words_name_leaves_out_markdown(platform, naming, text, expected):
    naming.error = RuntimeError("Synthetic provider failure")  # the first-words name stays
    settle(platform, submit(platform, ScriptedAgentStream(reply("An answer.")), "first", text))
    assert title(platform) == expected


@pytest.mark.parametrize(("answer", "expected"), [
    ("**Bold plan** for `May`", "Bold plan for May"),  # It lost only its outer marks: "Bold plan** for `May" (U24).
    ('**Title:** "A *quiet* garden plan."', "A quiet garden plan"),
    ("Rename snake_case in 2*3 files", "Rename snake_case in 2*3 files"),
])
def test_the_smart_name_leaves_out_markdown(platform, naming, answer, expected):
    naming.answer = answer
    settle(platform, submit(platform, ScriptedAgentStream(reply("An answer.")), "first"))
    assert title(platform) == expected


@pytest.mark.parametrize(("answer", "expected"), [
    ("</think>\n\nCornwall Coast Walk", "Cornwall Coast Walk"),
    ("</think></think> Cornwall Coast Walk", "Cornwall Coast Walk"),
    ("<think>\n\n</think>\n\nCornwall Coast Walk", "Cornwall Coast Walk"),
    ("<think>They want a walk.</think>Cornwall Coast Walk", "Cornwall Coast Walk"),
    ("They want a walk.\nSo a title.\n</think>\n\nCornwall Coast Walk", "Cornwall Coast Walk"),
    ("</think>", FIRST_WORDS),  # The chat was then called "</think>" in the sidebar.
    ("**Title:** `</think>`", FIRST_WORDS),
    ("<think>They want a title of three to six", FIRST_WORDS),  # The token cap came first.
    ("What the </think> Tag Means", "What the </think> Tag Means"),
])
def test_a_think_tag_is_never_a_chats_name(platform, naming, answer, expected):
    naming.answer = answer
    settle(platform, submit(platform, ScriptedAgentStream(reply("An answer.")), "first"))
    assert title(platform) == expected


@pytest.mark.parametrize("answer", ["Cornwall Coast Walking Trip", "I sorted the first notes."])
def test_keep_going_is_titled_from_the_persons_message_not_the_reply(platform, naming, answer):
    """U19: its first reply tells of a step, so the title is asked from the message alone, and a model that
    answers the task again instead of naming it leaves the message's first words."""
    from row_bot import goals
    from row_bot.application import conversation_followups

    naming.answer = answer
    barrier = StreamBarrier()
    fake = ScriptedAgentStream(reply("I sorted the first notes.", barrier))
    platform.stream_factory = fake.stream
    platform.resume_factory = fake.resume
    goal = goals.start_goal(CONVERSATION, FIRST)
    platform_model = conversation_followups._conversation_model
    conversation_followups._conversation_model = lambda *_: "fixture/model"
    try:
        conversation_followups.after_goal_change(platform, CONVERSATION, "start", goal)
    finally:
        conversation_followups._conversation_model = platform_model
    assert barrier.entered.wait(10)
    assert title(platform) == FIRST_WORDS
    goals.pause_goal(CONVERSATION)
    barrier.release.set()
    settle()
    [asked] = naming.requests
    assert FIRST in asked["messages"][1].content and "I sorted" not in asked["messages"][1].content
    assert title(platform) == (answer if answer.startswith("Cornwall") else FIRST_WORDS)
