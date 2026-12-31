"""A turn starts agents, then pauses for the person: whatever they answer, its agents' group ends with it.

The answer goes on as another run, and the group stayed with the first one: nothing closed it, so a finished
chat kept saying "Preparing agent work" for good. Real graph, approval gate, checkpoints and turns; the model
is scripted.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import time
from types import SimpleNamespace

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
import pytest

from tests.contracts.client_platform.test_headless_lifecycle import command, platform  # noqa: F401
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says
from tests.helpers.turn_workers import CEILING, join_or_fail, parent_at_rest, running_turn_workers

pytestmark = pytest.mark.subsystem
CHAT = "conversation-a"


@pytest.fixture
def chat(platform, monkeypatch):  # noqa: F811
    """conversation-a after a turn that started a helper and asked to run a command; the model asks for a second."""
    from row_bot import agent, agent_orchestrator as orchestrator, agent_runs, threads
    from row_bot.application import client_platform
    from row_bot.tools import approval_gate

    monkeypatch.setattr(client_platform, "client_platform_service", platform)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "block")

    @tool
    def start_helper(config: RunnableConfig) -> str:
        """Start one helper."""
        group = orchestrator.create_or_get_orchestration(
            parent_thread_id=CHAT, parent_generation_id=config["configurable"]["generation_id"],
            root_objective="Finish the film.", model_ref="fixture/model", approval_mode="block",
            runtime_surface="normal_chat", orchestration_version=2)
        agent_runs.create_agent_run(run_id="helper", status="running", parent_thread_id=CHAT,
                                    thread_id="helper-thread", prompt="Find the music", model_override="fixture/model")
        orchestrator.register_member(group["id"], "helper", required=True)
        return "Started."

    @tool
    def run_command(line: str) -> str:
        """Run one command."""
        allowed = approval_gate.request_approval({
            "tool": "run_command", "label": "Run shell command", "args": {"line": line},
            "description": f"Run shell command: {line}"})
        return "Ran." if allowed is True else "Not run."

    model = ScriptedModel(responses=[asks(call("start_helper", "c1")), asks(call("run_command", "c2", line="render")),
                                     asks(call("run_command", "c3", line="check")), says("The film is ready."),
                                     says("Okay.")], seen=[])
    AgentTurns(monkeypatch, model, [start_helper, run_command], thread_id=CHAT)
    threads._set_thread_model_override(CHAT, "fixture/model")
    platform.stream_factory, platform.resume_factory = agent.stream_agent, agent.resume_stream_agent
    woken: list[tuple[str, object]] = []

    def wake(_group, _context, _tools, config) -> str:
        woken.append((config["configurable"]["thread_event_messages"][-1]["content"],
                      config["configurable"].get("tool_allowlist")))
        return "The film is ready, with its music."

    orchestrator.set_test_executors(parent=wake, delivery=lambda *_: True)

    class Chat:
        """``woken``: what the turn was told, and the only tools it may use (None: all), each time its helper woke it."""

        def __init__(self) -> None:
            self.woken = woken

        def send(self, text: str, key: str) -> None:
            revision = str(threads.get_thread_composer_context(CHAT)["client_revision"])
            platform.execute(owner_id="owner", idempotency_key=key, target=CHAT,
                             command=command("conversation.submit", key, {
                                 "text": text,
                                 "model_selection": {"provider_id": "fixture", "model_ref": "fixture/model"}}, revision))

        def waits(self) -> list[str]:
            from row_bot.tasks import _get_conn

            for handle in platform.registry.active(CHAT):
                assert handle.producer_done.wait(CEILING)
            with _get_conn() as conn:
                return [str(row[0]) for row in conn.execute(
                    "SELECT id FROM approval_requests WHERE source_thread_id = ? AND status = 'pending'", (CHAT,))]

        def answer(self, decision: str) -> None:
            [asked] = self.waits()
            platform._resolve_approval(asked, {"decision": decision})

        def helper_ends(self) -> None:
            agent_runs.finish_agent_run("helper", "completed", summary="Found the music.")

        def agents(self) -> str:
            """What the conversations list says its agents are doing."""
            [group] = orchestrator.list_orchestrations(parent_thread_id=CHAT)
            for worker in running_turn_workers():  # The end of a turn is what lets its agents go.
                join_or_fail(worker)
            parent_at_rest(orchestrator, group["id"])
            return orchestrator.get_thread_orchestration_activity([CHAT])[CHAT]["state"]

    chat = Chat()
    chat.send("Finish the film", "first")
    assert chat.waits()
    yield chat
    orchestrator.set_test_executors()


@pytest.mark.parametrize(("decision", "agents"), [
    ("approve", "terminal"),
    # A no ends the turn before it read what its helper found: that is kept for Resume, and nothing looks busy.
    ("reject", "attention"),
])
def test_a_turn_that_goes_on_after_two_answers_closes_its_agents(chat, decision, agents):
    chat.helper_ends()
    chat.answer("approve")
    chat.answer(decision)
    assert not chat.waits()
    assert chat.agents() == agents


def test_agents_still_working_when_the_turn_ends_wake_it_when_they_finish(chat):
    chat.answer("approve")
    chat.answer("approve")
    assert not chat.waits()
    chat.helper_ends()
    assert chat.agents() == "terminal"


@pytest.fixture
def buddy_says(platform, monkeypatch):  # noqa: F811
    """What a page shows beside Buddy, once the word for a moment has gone."""
    from row_bot.buddy import brain, client_service, events

    ahead, real = [0.0], time.time
    fresh = brain.BuddyBrain()
    fresh._last_event_id = getattr(events.get_buddy_event_bus().latest(), "id", 0)
    monkeypatch.setattr(brain, "_brain", fresh)
    monkeypatch.setattr(brain, "time", SimpleNamespace(time=lambda: real() + ahead[0]))

    def says() -> str:
        client_service.read_buddy(validate=lambda: None)
        ahead[0] += 6
        return client_service.read_buddy(validate=lambda: None).status.label

    return says


def test_buddy_says_the_agents_work_after_a_message_the_waiting_turn_takes_up(buddy_says, chat):
    """That message's own turn ends without a reply: Buddy went on "Thinking", even after everything had ended."""
    chat.answer("approve")
    chat.answer("approve")
    assert not chat.waits()
    chat.send("Add titles too", "second")
    chat.waits()
    assert chat.agents() == "active" and chat.woken[0][0] == "Add titles too"
    assert buddy_says() == "Agents working"
    chat.helper_ends()
    assert chat.agents() == "terminal"
    assert buddy_says() == "Idle"


def test_a_no_stays_a_no_when_a_helper_ends_later(chat):
    """The helper's end woke the turn with every tool and the words "Continue as the original parent"."""
    chat.answer("reject")
    assert not chat.waits()
    chat.helper_ends()
    assert chat.agents() == "terminal"
    [(told, tools)] = chat.woken
    assert "Found the music." in told and "The person said no" in told and "Continue as" not in told
    assert tools == []


def test_a_message_after_a_no_goes_on_with_everything(chat):
    chat.answer("reject")
    assert not chat.waits()
    chat.send("Do the sound instead", "second")
    chat.waits()
    assert chat.agents()
    [(told, tools)] = chat.woken
    assert (told, tools) == ("Do the sound instead", None)


@pytest.mark.parametrize(("ends", "agents"), [
    ("a new message", "terminal"), ("stop", "terminal"), ("a day without an answer", "attention")])
def test_a_paused_turn_that_never_goes_on_lets_its_agents_go(chat, platform, ends, agents):  # noqa: F811
    chat.helper_ends()
    if ends == "a new message":
        chat.send("Leave the film, thanks", "second")
        chat.waits()
    elif ends == "stop":
        platform.stop_conversation(CHAT)
    else:
        platform.withdraw_stale_approvals(datetime.now() + timedelta(days=2))
    assert chat.agents() == agents
