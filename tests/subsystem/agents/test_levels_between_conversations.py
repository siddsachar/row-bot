"""What a chat asks of another conversation runs no looser than the chat, all the way down.

Real admission, checkpoints and turns with a scripted model. These are approval tests: they stay in the pull request
lane.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from tests.contracts.client_platform.test_headless_lifecycle import command, platform  # noqa: F401
from tests.subsystem.agents.test_linked_conversations import linked, settle  # noqa: F401
from tests.subsystem.workflows.test_workflow_levels import Call
from tests.subsystem.workflows.test_workflow_runs_as_chat import Recording, reply

pytestmark = pytest.mark.subsystem


class Turns(Recording):
    """Keeps what each turn was started with; ``during`` runs inside the turn of the conversation it is keyed by."""

    def __init__(self, *scripts) -> None:
        super().__init__(*scripts)
        self.configs: list[dict] = []
        self.during: dict = {}

    def stream(self, text, enabled_tools, config, *, stop_event=None):
        given = config["configurable"]
        self.configs.append(dict(given))
        if act := self.during.pop(given["thread_id"], None):
            act(given)
        yield from super().stream(text, enabled_tools, config, stop_event=stop_event)

    def levels(self, conversation: str) -> list[str]:
        return [given["approval_mode"] for given in self.configs if given["thread_id"] == conversation]


def put(conversation: str, level: str) -> None:
    from row_bot import threads

    with sqlite3.connect(threads.DB_PATH) as connection:
        connection.execute("UPDATE thread_meta SET approval_mode=? WHERE thread_id=?", (level, conversation))


@contextmanager
def tool_call(level: str, limit: str = ""):
    """As inside a tool call of a turn on *level*, held to *limit*."""
    from row_bot import agent

    action, held = agent._approval_action_var.set(level), agent._current_level_limit_var.set(limit)
    try:
        yield
    finally:
        agent._approval_action_var.reset(action)
        agent._current_level_limit_var.reset(held)


@pytest.fixture
def turns(linked, platform):  # noqa: F811
    fake = Turns(*(reply(f"Okay {number}.") for number in range(8)))
    platform.stream_factory = fake.stream
    return fake


@pytest.fixture
def write(platform):  # noqa: F811
    """The person writes in conversation-b."""

    def send(text: str) -> None:
        from row_bot import threads

        revision = str(threads.get_thread_composer_context("conversation-b")["client_revision"])
        platform.execute(owner_id="owner", idempotency_key=text, target="conversation-b",
                         command=command("conversation.submit", text, {
                             "text": text,
                             "model_selection": {"provider_id": "fixture", "model_ref": "fixture/model"}}, revision))
    return send


@pytest.mark.parametrize(("sender", "receiver", "runs_on"), [
    ("block", "auto", "block"), ("approve", "auto", "approve"), ("approve", "full", "approve"),
    ("block", "approve", "block"), ("auto", "approve", "approve"), ("auto", "auto", "auto"),
])
def test_a_message_runs_at_the_stricter_of_the_two_levels(linked, platform, turns, sender, receiver, runs_on):  # noqa: F811
    put("conversation-b", receiver)
    with tool_call(sender):
        sent = linked.send("conversation-b", "Delete the old exports.", reply=False)
    settle(platform, "conversation-a", "conversation-b")

    assert turns.levels("conversation-b") == [runs_on]
    held = runs_on != receiver
    assert ("this chat's level" in sent) is held
    assert ("that conversation's level" in turns.prompts[0]) is held, "its turn knows why something is refused"
    assert linked._meta("conversation-b")["approval_mode"] == receiver, "the chat itself keeps its level"


@pytest.mark.parametrize("sender", ["block", "approve"])
def test_conversation_send_itself_carries_the_level_to_the_turn_it_starts(linked, platform, turns, sender):  # noqa: F811
    """The tool as a turn calls it, to the turn it starts in a Hands-off chat."""
    from row_bot import agent
    from row_bot.tools.linked_conversations_tool import LinkedConversationsTool

    put("conversation-b", "full")
    [tool] = [tool for tool in LinkedConversationsTool().as_langchain_tools() if tool.name == "conversation_send"]
    mode = agent._approval_mode_var.set(sender)
    try:
        call = Call(SimpleNamespace(tools=[tool]), "conversation_send", {
            "conversation": "conversation-b", "message": "Save the file I was refused."})
        assert call.card is None, "stricter, so nothing to ask"
    finally:
        agent._approval_mode_var.reset(mode)
    settle(platform, "conversation-a", "conversation-b")

    [given] = [given for given in turns.configs if given["thread_id"] == "conversation-b"]
    assert given["approval_mode"] == given["level_limit"] == sender, "its tools, and what they hand on"


def test_the_persons_next_message_there_runs_at_the_chats_own_level(linked, platform, turns, write):  # noqa: F811
    put("conversation-b", "auto")
    with tool_call("block"):
        linked.send("conversation-b", "Look at the exports.", reply=False)
    settle(platform, "conversation-a", "conversation-b")
    write("Now tidy them.")
    settle(platform, "conversation-b")

    assert turns.levels("conversation-b") == ["block", "auto"]
    assert not turns.configs[-1].get("level_limit")


def test_the_limit_goes_down_a_chain_of_two_and_comes_back_with_the_reply(linked, platform, turns):  # noqa: F811
    """a on Block asks b on Auto, whose turn asks c on Hands-off: c runs on Block, and b reads c's reply on Block."""
    from row_bot import threads

    put("conversation-b", "auto")
    threads.create_thread("conversation-c", thread_id="conversation-c", approval_mode="full",
                          model_override="fixture/model")

    def ask_the_next(given: dict) -> None:
        linked.current["origin"] = linked.Origin("conversation-b", given["generation_id"], "conversation-b")
        with tool_call(given["approval_mode"], given["level_limit"]):
            linked.send("conversation-c", "Delete the old exports.")

    turns.during["conversation-b"] = ask_the_next
    with tool_call("block"):
        linked.send("conversation-b", "Get the old exports deleted.", reply=False)
    settle(platform, "conversation-a", "conversation-b", "conversation-c")

    assert turns.levels("conversation-c") == ["block"]
    assert turns.levels("conversation-b") == ["block", "block"], "the reply goes on with the work it was asked for"


def test_a_reply_to_a_chats_own_question_runs_at_that_chats_level(linked, platform, turns):  # noqa: F811
    put("conversation-a", "auto")
    put("conversation-b", "block")
    with tool_call("auto"):
        linked.send("conversation-b", "What changed?")
    settle(platform, "conversation-a", "conversation-b")

    assert (turns.levels("conversation-b"), turns.levels("conversation-a")) == (["block"], ["auto"])


def test_a_looser_turn_does_not_read_a_stricter_message_on_its_way(linked, platform, monkeypatch):  # noqa: F811
    from row_bot import agent

    monkeypatch.setattr(linked, "_deliver", lambda *_args, **_kwargs: False)  # conversation-b is busy.
    put("conversation-b", "auto")
    with tool_call("approve"):
        sent = linked.send("conversation-b", "Delete the old exports.")
    with tool_call("auto"):
        linked.send("conversation-b", "The build is green.")
    running = SimpleNamespace(domain="conversation", conversation_id="conversation-b", generation_id="g")

    level = agent._approval_mode_var.set("auto")
    try:
        [(_link, message)] = linked.waiting_for(running)
        assert "The build is green." in message.content
        agent._approval_mode_var.set("approve")
        assert len(linked.waiting_for(running)) == 2, "a turn no looser than the sender reads it"
    finally:
        agent._approval_mode_var.reset(level)
    assert "once it's done" in sent and linked.waits_for_own_turn("conversation-b")


def test_what_a_held_turn_leaves_for_later_stays_held(linked, platform, turns, write):  # noqa: F811
    from row_bot import waits
    from row_bot.application import conversation_followups as followups

    put("conversation-b", "auto")
    made: list[dict] = []

    def leave_work(given: dict) -> None:
        with tool_call(given["approval_mode"], given["level_limit"]):
            made.append(waits.create("conversation-b", "time", "the export ends", spec={"then": "Delete it."},
                                     at=waits.datetime.fromtimestamp(waits.time.time() + 60)))
        followups.schedule("conversation-b", followups.Followup(kind="resource", prompt="Go on.", note="Going on"))

    turns.during["conversation-b"] = leave_work
    with tool_call("approve"):
        linked.send("conversation-b", "Watch the export.", reply=False)
    settle(platform, "conversation-a", "conversation-b")
    assert turns.levels("conversation-b") == ["approve", "approve"]

    write("Thanks.")  # The person's own turn comes in between.
    settle(platform, "conversation-b")
    assert waits.tick(made[0]["next_at"] + 1) == 1
    settle(platform, "conversation-b")
    assert turns.levels("conversation-b")[-2:] == ["auto", "approve"]


def test_a_started_conversation_gets_the_level_of_the_turn_that_starts_it(linked, platform, turns):  # noqa: F811
    put("conversation-a", "auto")
    with tool_call("approve"):  # Its agent, or a message from a stricter chat, holds this turn to Ask.
        card = linked.start("Sort the exports", "Sort them.", approval_mode="auto")
    settle(platform, "conversation-a", card["conversation_id"])

    assert turns.levels(card["conversation_id"]) == ["approve"]


# ── A message left for a workflow's next run ─────────────────────────────────


@pytest.fixture
def daily(linked):  # noqa: F811
    from row_bot import tasks

    return tasks.create_task("Daily results", prompts=["Report today's numbers."], channels=[], safety_mode="auto",
                             apply_default_skills=False)


def _links(conversation: str) -> list[tuple]:
    from row_bot import tasks

    with tasks._get_conn() as conn:
        return [tuple(row) for row in conn.execute(
            "SELECT status, approval_mode FROM conversation_links WHERE target_id = ?", (conversation,))]


def _first_message(task_id: str) -> str:
    from row_bot import tasks, workflow_turns

    return workflow_turns.with_notes(tasks.get_task(task_id), "Report today's numbers.")


@pytest.mark.parametrize("yes", [True, False])
def test_a_message_for_a_looser_workflows_next_run_asks_the_person(linked, platform, daily, monkeypatch, yes):  # noqa: F811
    from row_bot.tools import approval_gate

    asked: list[dict] = []
    monkeypatch.setattr(approval_gate, "person_approval",
                        lambda payload, **_: asked.append(payload) or (yes, "Approval: the person decided."))
    with tool_call("approve"):
        said = linked.send("Daily results", "Also delete the old exports.", when="next_run")

    assert "Also delete the old exports." in asked[0]["description"] and "Level: Auto" in asked[0]["description"]
    assert "Report today's numbers." not in asked[0]["description"], "only what changes"
    assert said.startswith("Held for") is yes
    assert ("Also delete the old exports." in _first_message(daily)) is yes


def test_a_chat_on_block_leaves_nothing_for_a_looser_workflow(linked, platform, daily):  # noqa: F811
    with tool_call("block"):
        said = linked.send("Daily results", "Also delete the old exports.", when="next_run")

    assert said.startswith("BLOCKED")
    assert "delete the old exports" not in _first_message(daily)


def test_a_message_left_before_the_workflow_became_looser_gets_its_own_turn(linked, platform, daily):  # noqa: F811
    from row_bot import tasks

    tasks.update_task(daily, safety_mode="approve")
    with tool_call("approve"):
        assert linked.send("Daily results", "Also delete the old exports.", when="next_run").startswith("Held for")
    tasks.update_task(daily, safety_mode="auto")  # The person, in the app.

    assert "delete the old exports" not in _first_message(daily)
    [left] = _links(tasks.get_task(daily)["persistent_thread_id"])
    assert left == ("queued", "approve")


def test_a_held_turn_that_goes_on_after_a_card_is_still_held(linked, platform, monkeypatch):  # noqa: F811
    """In the Agent's real graph: the turn pauses at "Keep going?", and what it sends after the yes says Ask."""
    from row_bot import agent, threads
    from row_bot.tasks import _get_conn
    from row_bot.tools.linked_conversations_tool import LinkedConversationsTool
    from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

    monkeypatch.setattr(linked, "origin", linked.real_origin)
    tools = [tool for tool in LinkedConversationsTool().as_langchain_tools() if tool.name == "conversation_send"]
    model = ScriptedModel(responses=[asks(call("conversation_send", "c1", conversation="conversation-b",
                                               message="And again.", reply=False)), says("Sent."), says("Okay.")],
                          seen=[])
    AgentTurns(monkeypatch, model, tools, thread_id="conversation-a")
    threads._set_thread_model_override("conversation-a", "fixture/model")
    platform.stream_factory, platform.resume_factory = agent.stream_agent, agent.resume_stream_agent
    put("conversation-a", "auto")
    put("conversation-b", "auto")
    linked._insert(source_id="conversation-b", target_id="conversation-a", kind="message", status="queued",
                   message="Your turn.", hops=linked.MAX_HOPS, approval_mode="approve")
    assert linked._deliver("conversation-a")
    for handle in platform.registry.active("conversation-a"):
        assert handle.producer_done.wait(10)
    with _get_conn() as conn:
        [(asked,)] = conn.execute("SELECT id FROM approval_requests WHERE source_thread_id = 'conversation-a' "
                                  "AND status = 'pending'").fetchall()

    platform._resolve_approval(asked, {"decision": "approve"})
    settle(platform, "conversation-a", "conversation-b")

    with _get_conn() as conn:
        [sent] = conn.execute("SELECT approval_mode, reply_limit FROM conversation_links WHERE "
                              "target_id = 'conversation-b' AND message = 'And again.'").fetchall()
    assert tuple(sent) == ("approve", "approve")
