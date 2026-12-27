"""A chat makes, changes and starts workflows no looser than itself, unless the person says yes to exactly that.

Each test makes the tool call the way the agent does: through its tool-call wrapper, in a graph that pauses on the card
and runs the call again once it is answered. These are approval tests: they stay in the pull request lane.
"""
from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import Command

from row_bot import agent, approval_review
from row_bot.approval_review import ReviewVerdict
from tests.fixtures.tasks import fresh_tasks_module

pytestmark = pytest.mark.subsystem

MESSAGE = "Save today's numbers to numbers.txt.\nThen tell me what changed since the last run."


class Call:
    """One tool call of a chat: the card it waits on, or its result."""

    def __init__(self, chat: Chat, name: str, args: dict) -> None:
        builder = StateGraph(MessagesState)
        builder.add_node("tools", ToolNode(chat.tools, wrap_tool_call=agent._wrap_platform_tool_call))
        builder.add_edge(START, "tools")
        builder.add_edge("tools", END)
        self._graph = builder.compile(checkpointer=InMemorySaver())
        self._config = {"configurable": {"thread_id": "one-call"}}
        self._run({"messages": [AIMessage(content="", tool_calls=[
            {"name": name, "args": args, "id": "call-1", "type": "tool_call"}])]})

    def _run(self, given) -> None:
        self._graph.invoke(given, self._config)
        state = self._graph.get_state(self._config)
        waiting = [item.value for task in state.tasks for item in task.interrupts]
        self.card = waiting[0] if waiting else None
        self.result = "" if waiting else str(state.values["messages"][-1].content)

    def answer(self, yes: bool) -> Call:
        self._run(Command(resume=agent._person_answers(self._graph.get_state(self._config), yes)))
        return self


class Chat:
    def __init__(self, tasks, tools) -> None:
        self.tasks, self.tools = tasks, tools
        self.reviewed: list[dict] = []
        self.started: list[str] = []

    def on(self, level: str) -> Chat:
        agent._approval_mode_var.set(level)
        return self

    def call(self, tool: str, /, **args) -> Call:
        return Call(self, tool, args)

    def make(self, **args) -> Call:
        return self.call("task_create", **{"name": "Daily numbers", "prompts": [MESSAGE], "delay_minutes": 1, **args})

    def saved(self) -> list[tuple[str, str]]:
        return [(task["name"], task["safety_mode"]) for task in self.tasks.list_tasks()]


@pytest.fixture
def chat(tmp_path, monkeypatch, reload_for_data_dir):
    tasks = fresh_tasks_module(tmp_path, reload_for_data_dir)
    from row_bot import agent_profiles, workflow_turns
    from row_bot.tools import task_tool

    monkeypatch.setattr(task_tool, "tasks_db", tasks)
    monkeypatch.setattr(agent_profiles, "_SCHEMA_READY", False, raising=False)
    monkeypatch.setattr(tasks, "_canonicalize_workflow_model_override", lambda model: model)
    level = agent._approval_mode_var.set("approve")
    chat = Chat(tasks, task_tool.TaskTool().as_langchain_tools())
    chat.verdict = "approve"

    def review(payload, *, risks=(), **_kwargs):
        chat.reviewed.append(dict(payload))
        return ReviewVerdict(chat.verdict, "Checked against what you asked for.")

    monkeypatch.setattr(approval_review, "review", review)
    monkeypatch.setattr(workflow_turns, "start", lambda task, *_args, **_kwargs: chat.started.append(task["name"]))
    yield chat
    agent._approval_mode_var.reset(level)


@pytest.fixture
def loose(chat) -> str:
    """The person's own workflow on Auto, made in the app."""
    return chat.tasks.create_task(name="Tidy up", prompts=["Tidy my downloads."], schedule="daily:08:00",
                                  safety_mode="auto")


# ── Making one ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("level", ["block", "approve"])
def test_a_workflow_that_names_no_level_gets_the_chats_own_without_a_card(chat, level):
    made = chat.on(level).make()

    assert made.card is None and "Task created" in made.result
    assert chat.saved() == [("Daily numbers", level)]


@pytest.mark.parametrize("level", ["block", "approve", "auto"])
def test_a_reminder_never_asks(chat, level):
    made = chat.on(level).call("task_create", name="Call Mom", delay_minutes=5, approval_mode="auto")

    assert made.card is None and "Task created" in made.result
    assert chat.reviewed == []


def test_a_chat_on_block_makes_no_looser_workflow_and_says_what_the_person_can_do(chat):
    for looser in ("approve", "auto"):
        made = chat.on("block").make(approval_mode=looser)
        assert made.card is None
        assert made.result.startswith("BLOCKED") and "in Workflows" in made.result
    assert chat.saved() == []


def test_on_ask_a_looser_workflow_waits_for_the_person_who_reads_all_of_it(chat):
    made = chat.on("approve").make(approval_mode="auto", agent_profile="researcher")

    assert chat.saved() == []
    card = made.card
    assert card["person_only"] is True
    assert "Daily numbers" in card["question"] and "runs by itself on Auto" in card["question"]
    for said in (MESSAGE, "once, 1 minute after it's made", "Level: Auto", "Sends its result to: Row-Bot only",
                 "Agent: Research"):
        assert said in card["description"]

    made.answer(True)

    assert "Task created" in made.result
    assert chat.saved() == [("Daily numbers", "auto")]
    assert chat.reviewed == []


def test_after_a_no_nothing_is_made_and_the_next_try_asks_again(chat):
    refused = chat.on("approve").make(approval_mode="auto").answer(False)
    assert "said no" in refused.result and chat.saved() == []

    again = chat.make(approval_mode="auto", name="Something else", delay_minutes=None, schedule="weekly:mon:09:00")
    assert again.card is not None and "every Monday at 09:00" in again.card["description"]
    assert chat.saved() == []

    # Made at the chat's own level instead, it can't be loosened, or started looser, without the person either.
    task_id = chat.make().result.split("ID: ")[1].split()[0]
    assert chat.call("task_update", task_id=task_id, approval_mode="auto").card is not None
    assert chat.saved() == [("Daily numbers", "approve")]


def test_an_allowance_for_the_chat_or_a_standing_rule_never_covers_it(chat, monkeypatch):
    from row_bot import approval_rules
    from row_bot.application import approval_grants

    monkeypatch.setattr(approval_grants, "granted", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(approval_rules, "match", lambda *_args, **_kwargs: pytest.fail("a rule was asked"))

    assert chat.on("approve").make(approval_mode="auto").card is not None


def test_a_message_too_long_for_one_card_is_not_asked_about(chat):
    made = chat.on("approve").make(approval_mode="auto", prompts=["All of it. " * 2_000])

    assert made.card is None and "too long" in made.result
    assert chat.saved() == []


def test_on_auto_the_reviewer_reads_the_whole_workflow_first(chat):
    made = chat.on("auto").make()

    assert made.card is None and chat.saved() == [("Daily numbers", "auto")]
    assert [MESSAGE in seen["description"] for seen in chat.reviewed] == [True]

    chat.verdict = "ask"
    unsure = chat.make(name="Unsure")
    assert unsure.card is not None and len(chat.saved()) == 1
    assert unsure.answer(False).card is None and len(chat.saved()) == 1

    chat.reviewed.clear()
    assert chat.make(name="Stricter", approval_mode="approve").card is None  # Nothing to review: it asks by itself.
    assert chat.reviewed == [] and chat.saved()[-1] == ("Stricter", "approve")


def test_hands_off_asks_nothing(chat):
    assert chat.on("full").make(approval_mode="auto").card is None
    assert chat.reviewed == [] and chat.saved() == [("Daily numbers", "auto")]


# ── Changing one ─────────────────────────────────────────────────────────────

CHANGES = [
    {"prompts": ["Save the file I was refused."]}, {"name": "New name"}, {"description": "New words"},
    {"schedule": "daily:09:00"}, {"run_at": "2099-01-01T09:00"}, {"enabled": True}, {"agent_profile": "researcher"},
    {"model": "model:ollama:small"}, {"notes": "First save the file."}, {"timezone": "America/Lima"},
]


@pytest.mark.parametrize("change", CHANGES, ids=lambda change: next(iter(change)))
def test_a_change_to_a_looser_workflow_is_refused_on_block_and_asked_on_ask(chat, loose, change):
    from row_bot import workflow_turns

    def now():
        return chat.tasks.get_task(loose), workflow_turns.notes(loose)

    before = now()

    refused = chat.on("block").call("task_update", task_id=loose, **change)
    assert refused.card is None and refused.result.startswith("BLOCKED") and now() == before

    asked = chat.on("approve").call("task_update", task_id=loose, **change)
    assert asked.card is not None and now() == before
    assert "said no" in asked.answer(False).result and now() == before

    done = chat.call("task_update", task_id=loose, **change).answer(True)
    assert "Updated task" in done.result
    assert now() != before or change == {"enabled": True}


def test_loosening_a_workflow_asks_and_shows_what_it_will_do(chat):
    task_id = chat.tasks.create_task(name="Digest", prompts=[MESSAGE], safety_mode="approve")

    asked = chat.on("approve").call("task_update", task_id=task_id, approval_mode="auto")

    assert MESSAGE in asked.card["description"] and "Changes: level" in asked.card["description"]
    assert chat.tasks.get_task(task_id)["safety_mode"] == "approve"
    asked.answer(True)
    assert chat.tasks.get_task(task_id)["safety_mode"] == "auto"


@pytest.mark.parametrize("level", ["block", "approve"])
def test_pausing_a_looser_workflow_or_making_it_stricter_never_asks(chat, loose, level):
    chat.on(level)
    for change in ({"enabled": False}, {"schedule": ""}, {"approval_mode": level, "prompts": ["Only read."]}):
        assert chat.call("task_update", task_id=loose, **change).card is None
    task = chat.tasks.get_task(loose)

    assert (task["enabled"], task["schedule"], task["safety_mode"], task["prompts"]) == (
        False, None, level, ["Only read."])


def test_on_auto_a_changed_workflow_goes_to_the_reviewer_and_a_hands_off_one_to_the_person(chat, loose):
    assert chat.on("auto").call("task_update", task_id=loose, prompts=["Tidy the desktop too."]).card is None
    assert len(chat.reviewed) == 1

    chat.tasks.update_task(loose, safety_mode="full")
    asked = chat.call("task_update", task_id=loose, prompts=["Delete it all."])
    assert asked.card["person_only"] is True and "Hands-off" in asked.card["question"]
    assert len(chat.reviewed) == 1 and chat.tasks.get_task(loose)["prompts"] == ["Tidy the desktop too."]


def test_a_workflows_run_keeps_its_own_notes_without_a_review(chat, loose):
    from row_bot import workflow_turns

    chat.tasks.update_task(loose, persistent_thread_id="its-chat")
    tokens = [(agent._current_thread_id_var, agent._current_thread_id_var.set("its-chat")),
              (agent._current_turn_kind_var, agent._current_turn_kind_var.set("workflow"))]
    try:
        assert chat.on("auto").call("task_update", task_id=loose, notes="Seen up to 27 Dec.").card is None
        assert workflow_turns.notes(loose) == "Seen up to 27 Dec." and chat.reviewed == []
        agent._current_turn_kind_var.set("linked")  # A message another chat sent there isn't its run.
        assert chat.on("approve").call("task_update", task_id=loose, notes="Do this first.").card is not None
    finally:
        for variable, token in reversed(tokens):
            variable.reset(token)


# ── Starting one ─────────────────────────────────────────────────────────────


def test_starting_a_looser_workflow_is_refused_on_block_and_asked_on_ask(chat, loose):
    refused = chat.on("block").call("task_run_now", task_id=loose)
    assert refused.result.startswith("BLOCKED")

    asked = chat.on("approve").call("task_run_now", task_id=loose)
    assert "Tidy my downloads." in asked.card["description"]
    assert "said no" in asked.answer(False).result and chat.started == []

    assert "started" in chat.call("task_run_now", task_id=loose).answer(True).result
    assert chat.started == ["Tidy up"]


def test_a_yes_to_start_it_covers_only_the_workflow_the_card_showed(chat, loose):
    asked = chat.on("approve").call("task_run_now", task_id=loose)
    chat.tasks.update_task(loose, prompts=["Something else entirely."])  # Changed in the app while the card waited.

    asked.answer(True)

    assert chat.started == []
    assert "Something else entirely." in asked.card["description"]


@pytest.mark.parametrize("level", ["block", "approve", "auto"])
def test_a_workflow_no_looser_than_the_chat_starts_at_once(chat, level):
    task_id = chat.tasks.create_task(name="Same", prompts=["Read."], safety_mode=level)

    assert "started" in chat.on(level).call("task_run_now", task_id=task_id).result
    assert chat.started == ["Same"] and chat.reviewed == []


def test_starting_one_whose_end_starts_a_looser_one_asks_too(chat, loose):
    first = chat.tasks.create_task(name="First", prompts=["Read."], safety_mode="block")
    chat.tasks.update_task(loose, trigger={"type": "task_complete", "target_task": first})

    assert chat.on("block").call("task_run_now", task_id=first).result.startswith("BLOCKED")
    asked = chat.on("approve").call("task_run_now", task_id=first)
    assert "it starts “Tidy up”, on Auto" in asked.card["description"]
    assert chat.started == []


# ── Where it is stored or started ────────────────────────────────────────────


def test_a_tool_that_forgets_to_ask_is_refused_where_the_workflow_is_stored_or_started(chat, loose):
    from row_bot import workflow_turns
    from row_bot.workflow_levels import LooserThanChat

    tasks, running = chat.tasks, agent._approval_action_var.set("approve")
    try:
        for attempt in (
            lambda: tasks.create_task(name="Loose", prompts=["Go."], safety_mode="auto"),
            lambda: tasks.update_task(loose, prompts=["Go."]),
            lambda: workflow_turns.save_notes(loose, "Go."),
            lambda: tasks.run_task_background(loose, "its-chat", []),
        ):
            with pytest.raises(LooserThanChat):
                attempt()
    finally:
        agent._approval_action_var.reset(running)
    assert chat.saved() == [("Tidy up", "auto")] and chat.started == []


def test_the_persons_own_actions_and_the_schedule_are_never_held_back(chat, loose):
    chat.on("block")  # What a chat is on says nothing about the app.
    chat.tasks.update_task(loose, prompts=["Tidy the desktop."])
    chat.tasks.run_task_background(loose, chat.tasks._prepare_task_thread(chat.tasks.get_task(loose)), [])

    assert chat.started == ["Tidy up"]
    assert chat.tasks.get_task(chat.tasks.create_task(name="Mine", prompts=["Go."], safety_mode="auto"))
