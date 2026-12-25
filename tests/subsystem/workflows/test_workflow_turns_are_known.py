"""A workflow's run is known as one wherever it matters that nobody is there.

Since a run became a chat turn (F31), nothing told its tools it was a workflow's: a yes to one run's card for an
app that uses credits covered the next runs, and a payment in a run counted as the person's own request. Real
runs, graph, approval gate, cards, checkpoints and payment flow; the model, the app and the shop are made up.
"""
from __future__ import annotations

import json
import time
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.tools import StructuredTool, tool

from tests.contracts.client_platform.test_headless_lifecycle import command, platform  # noqa: F401
from tests.fixtures.payments import FakeShop
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says
from tests.subsystem.workflows.test_workflow_runs_as_chat import (  # noqa: F401
    create,
    resolve,
    settle,
    workflows,
)

pytestmark = pytest.mark.subsystem
MODEL = "fixture/model"
SPEAK = "mcp_voice_text_to_speech"
HELD = "won't ask again for this in this chat"


class Page:
    """The checkout page open in Row-Bot's browser."""

    def __init__(self, shop: FakeShop) -> None:
        self.shop = shop

    def page_text(self, _thread: str) -> tuple[str, str]:
        return self.shop.read()

    def person_still_for(self, _thread: str) -> float:
        return 3600.0

    def set_waiting(self, _thread: str, _words: str) -> None:
        pass

    def asks_for_card(self, _thread: str) -> bool:
        return False


class Runs:
    """One workflow, whose model does what each test scripts."""

    def __init__(self, tasks: Any, platform: Any, model: ScriptedModel, shop: FakeShop) -> None:  # noqa: F811
        self.tasks, self.platform, self.model, self.shop = tasks, platform, model, shop
        self.spoken: list[str] = []
        self.task = create(tasks, "Read me the news.", name="News")
        self.thread = tasks._prepare_task_thread(self.task)
        self.use_model(self.thread)
        self.sent = 0

    def use_model(self, thread_id: str) -> None:
        from row_bot import threads

        threads._set_thread_model_override(thread_id, MODEL)
        threads._set_thread_approval_mode(thread_id, "approve")

    def script(self, *replies: Any) -> None:
        self.model.responses.extend(replies)

    def run(self, how: str = "scheduled") -> None:
        """Start a run as the scheduler or Run now does, and wait until it ends or asks."""
        if how == "scheduled":
            self.tasks._on_task_fire(self.task["id"])
        else:
            from row_bot.tools import registry

            thread_id = self.tasks._prepare_task_thread(self.tasks.get_task(self.task["id"]))
            self.tasks.run_task_background(self.task["id"], thread_id,
                                           [item.name for item in registry.get_enabled_tools()])
        settle(self.platform, self.thread)

    def write(self, text: str, thread_id: str = "") -> None:
        """The person writes in a chat (the workflow's own by default), and its turn ends or asks."""
        from row_bot import threads

        thread_id, self.sent = thread_id or self.thread, self.sent + 1
        revision = str(threads.get_thread_composer_context(thread_id)["client_revision"])
        self.platform.execute(
            owner_id="owner", idempotency_key=f"write-{self.sent}", target=thread_id,
            command=command("conversation.submit", f"write-{self.sent}", {
                "text": text, "model_selection": {"provider_id": "fixture", "model_ref": MODEL}}, revision))
        self.rest(thread_id)

    def rest(self, thread_id: str) -> None:
        for handle in self.platform.registry.active(thread_id):
            assert handle.producer_done.wait(10)

    def cards(self, thread_id: str = "") -> list[dict[str, Any]]:
        """The cards that wait: what each says, with its id."""
        conn = self.tasks._get_conn()
        try:
            rows = conn.execute("SELECT id, approval_payload_json FROM approval_requests WHERE status = 'pending' "
                                "AND source_thread_id = ?", (thread_id or self.thread,)).fetchall()
        finally:
            conn.close()
        found = []
        for row in rows:
            payload = json.loads(row["approval_payload_json"])
            asked = payload.get("interrupt") or payload.get("interrupts")
            found.append({"id": row["id"], **(asked[0] if isinstance(asked, list) else asked)})
        return found

    def answer(self, decision: str = "approve", thread_id: str = "") -> None:
        [card] = self.cards(thread_id)
        self.sent += 1
        resolve(self.platform, card["id"], decision, f"answer-{self.sent}")
        settle(self.platform, thread_id or self.thread)

    def row_bot_starts(self, kind: str, thread_id: str) -> None:
        """A turn Row-Bot starts by itself in a chat: a watch that saw a change, a goal's next step."""
        from row_bot.application import conversation_followups as followups

        assert followups.start(self.platform, thread_id, followups.Followup(
            kind=kind, prompt="Go on.", note=kind, linked_from={"id": "conversation-b", "title": "Another chat"}))
        self.rest(thread_id)


@pytest.fixture
def runs(workflows, platform, monkeypatch, tmp_path):  # noqa: F811
    import row_bot.payments as payments
    from row_bot import agent, approval_review, sandbox_use
    from row_bot.application import approval_grants
    from row_bot.approval_rules import conversations_here
    from row_bot.browser.policy import Consequence
    from row_bot.mcp_client.runtime import Cost
    from row_bot.payments import store
    from row_bot.payments.model import Allowance, Money
    from row_bot.plugins.api import PluginAPI
    from row_bot.tools import browser_tool

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv(payments.PREVIEW_ENV, "1")
    payments.save_settings(payments.Settings(enabled=True, monthly_limit=Decimal("200"), currency="GBP"))
    store.add_allowance(Allowance("shop.example", Money.parse("50", "GBP"), Money.parse("150", "GBP"),
                                  ends_at=time.time() + 86_400))

    shop = FakeShop()
    page = Page(shop)
    spoken: list[str] = []
    speak = StructuredTool.from_function(lambda text: spoken.append(text) or f"Said: {text}", name=SPEAK,
                                         description="Text to audio")
    [speak] = agent._gate_changes([speak], {SPEAK}, "approve", app_asks={SPEAK},
                                  spends={SPEAK: Cost("Uses your Voice Lab credits: make speech.", True)})

    @tool
    def place_order() -> str:
        """Press Place order on the open checkout page."""
        return browser_tool._pay_on_page(page, agent.get_current_thread_id(), "browser_click",
                                         Consequence("pay", "Anker Store", "Place order"), shop.url, "press",
                                         lambda: shop.press() or "")

    @tool
    def start_helper(objective: str) -> str:
        """Start a helper, and go on once it asks or ends."""
        from row_bot import agent_runner, agent_runs

        run = agent_runner.spawn_agent_run(objective, parent_thread_id=agent.get_current_thread_id(),
                                           model_override=MODEL, enabled_tool_names=[])
        for _ in range(400):
            status = str(agent_runs.get_agent_run(run["id"])["status"])
            if status not in {"queued", "running"}:
                break
            time.sleep(0.025)
        helpers.append(str(run["thread_id"]))
        return f"The helper: {status}"

    @tool
    def look() -> str:
        """Look at what Row-Bot's own checks and a plugin are told about this turn."""
        seen.append({
            "plugin": PluginAPI.is_background_workflow(None), "sandbox": sandbox_use._request(conversations_here()),
            "reviewer": approval_review.current_request().source, "kind": agent.current_turn_kind()})
        return "Looked."

    helpers: list[str] = []
    seen: list[dict[str, Any]] = []
    model = ScriptedModel(responses=[], seen=[])
    AgentTurns(monkeypatch, model, [speak, place_order, start_helper, look], thread_id="unused")
    platform.stream_factory, platform.resume_factory = agent.stream_agent, agent.resume_stream_agent
    made = Runs(workflows, platform, model, shop)
    made.spoken, made.helpers, made.seen = spoken, helpers, seen
    yield made
    for thread_id in (made.thread, "conversation-a"):
        approval_grants.end_chat(thread_id)


def speaks(call_id: str, text: str = "Good morning") -> Any:
    return asks(call(SPEAK, call_id, text=text))


def orders(call_id: str) -> Any:
    return asks(call("place_order", call_id))


@pytest.mark.parametrize("how", ["scheduled", "by hand"])
def test_a_yes_to_credits_in_one_run_never_covers_the_next(runs, how):
    runs.script(speaks("c1"), says("Read."), speaks("c2"), says("Read again."))

    runs.run(how)
    [card] = runs.cards()
    assert card["description"].startswith("Uses your Voice Lab credits") and HELD not in card["description"]
    runs.answer()
    assert runs.spoken == ["Good morning"] and not runs.cards()

    runs.run(how)  # Nobody is there: it waits for the person again.
    assert runs.spoken == ["Good morning"] and len(runs.cards()) == 1


@pytest.mark.parametrize("how", ["scheduled", "by hand"])
def test_a_run_never_pays_from_an_allowance_it_doesnt_name(runs, how):
    from row_bot.payments import store

    runs.script(orders("c1"), says("Ordered."))

    runs.run(how)

    assert runs.shop.presses == 0
    [card] = runs.cards()
    assert card["question"] == "Pay £35.99 to shop.example?"
    [(payment, _at)] = store.recent()
    assert payment.origin == "workflow"


def test_a_run_that_goes_on_after_a_yes_is_still_the_run(runs):
    """Its next step after an answered card asks again, for credits and for a payment."""
    runs.script(speaks("c1"), speaks("c2", "The weather"), orders("c3"), says("All done."))

    runs.run()
    runs.answer()
    [card] = runs.cards()
    assert runs.spoken == ["Good morning"] and HELD not in card["description"]
    runs.answer()
    assert runs.spoken == ["Good morning", "The weather"] and runs.shop.presses == 0
    assert runs.cards()[0]["question"].startswith("Pay £35.99")
    runs.answer()
    assert runs.shop.presses == 1 and not runs.cards(), "the person's own yes pays"


@pytest.mark.parametrize("asked_by", ["this version", "the version before"])
def test_a_run_answered_after_a_restart_is_still_the_run(runs, monkeypatch, asked_by):
    from row_bot import agent
    from row_bot.application import client_platform
    from row_bot.projection.conversation import ConversationProjection
    from row_bot.runtime.executions import GenerationRuntimeRegistry

    runs.script(speaks("c1"), orders("c2"), says("Done."))
    runs.run()
    if asked_by == "the version before":  # Its cards didn't say what started their turn.
        conn = runs.tasks._get_conn()
        conn.execute("UPDATE approval_requests SET approval_payload_json = "
                     "json_remove(approval_payload_json, '$.turn_kind')")
        conn.commit()
        conn.close()

    registry = GenerationRuntimeRegistry()
    monkeypatch.setattr(client_platform, "generation_registry", registry)
    monkeypatch.setattr(client_platform, "conversation_projection", ConversationProjection(registry.server_epoch))
    runs.platform = client_platform.ClientPlatformService()
    runs.platform.resume_factory = agent.resume_stream_agent
    monkeypatch.setattr(client_platform, "client_platform_service", runs.platform)
    runs.answer()

    assert runs.spoken == ["Good morning"] and runs.shop.presses == 0
    assert runs.cards()[0]["question"].startswith("Pay £35.99")


def test_a_helper_a_run_starts_is_the_runs_too(runs):
    """Before its card is answered, and when it goes on after the yes."""
    runs.script(asks(call("start_helper", "c1", objective="Read the news aloud")), speaks("h1"), says("It asks."))
    runs.run()

    [helper] = runs.helpers
    [first] = runs.cards(helper)
    assert HELD not in first["description"] and runs.spoken == []

    runs.model.i = 0
    runs.model.responses = [speaks("h2", "The weather")]
    runs.platform.execute(owner_id="owner", idempotency_key="helper", target=first["id"],
                          command=command("approval.resolve", "helper", {"decision": "approve"}))
    cards = []
    for _ in range(400):
        cards = runs.cards(helper)
        if cards and cards[0]["id"] != first["id"]:
            break
        time.sleep(0.025)
    [second] = cards
    assert HELD not in second["description"] and runs.spoken == ["Good morning"]


def test_a_helper_a_run_starts_never_pays_from_an_allowance(runs):
    from row_bot.payments import store

    runs.script(asks(call("start_helper", "c1", objective="Order it")), orders("h1"), says("It asks."))
    runs.run()

    [helper] = runs.helpers
    assert runs.shop.presses == 0 and runs.cards(helper)[0]["question"].startswith("Pay £35.99")
    assert [payment.origin for payment, _at in store.recent()] == ["workflow"]


def test_the_person_writing_in_a_workflows_chat_is_the_person(runs):
    """Their yes holds for what they ask there, and their allowance pays; the next run still asks."""
    runs.script(says("Nothing new."), speaks("c1"), speaks("c2", "And this"), orders("c3"), says("Ordered."),
                speaks("c4", "The next run"))
    runs.run()

    runs.write("Read me this, then that, and order the charger")
    [card] = runs.cards()
    assert HELD in card["description"]
    runs.answer()
    assert runs.spoken == ["Good morning", "And this"] and not runs.cards()
    assert runs.shop.presses == 1

    runs.run()
    [card] = runs.cards()
    assert HELD not in card["description"] and "The next run" not in runs.spoken


@pytest.mark.parametrize("kind", ["watch", "goal", "linked"])
def test_what_row_bot_starts_by_itself_in_a_chat_asks_before_it_pays(runs, kind):
    """It is the chat's own work, not a run: the person's yes to credits there holds. A payment is never theirs."""
    chat = "conversation-a"
    runs.use_model(chat)
    runs.script(speaks("c1"), says("Read."), speaks("c2", "It changed"), orders("c3"))
    runs.write("Read me this", chat)
    runs.answer(thread_id=chat)

    runs.row_bot_starts(kind, chat)

    assert runs.spoken == ["Good morning", "It changed"]
    assert runs.shop.presses == 0 and runs.cards(chat)[0]["question"].startswith("Pay £35.99")


@pytest.mark.parametrize("kind", ["goal", "wait"])
def test_what_a_run_leaves_going_in_its_chat_counts_as_the_run(runs, kind):
    runs.script(says("Nothing new."), speaks("c1"))
    runs.run()

    runs.row_bot_starts(kind, runs.thread)

    [card] = runs.cards()
    assert HELD not in card["description"]


def test_every_check_and_plugin_is_told_a_run_from_the_person(runs, monkeypatch):
    # Even when the reviewer can't find the workflow (deleted while it runs).
    monkeypatch.setattr("row_bot.approval_review._workflow_request", lambda _thread: None)
    runs.script(asks(call("look", "c1")), says("Looked."), asks(call("look", "c2")), says("Looked."),
                asks(call("look", "c3")), says("Looked."))
    runs.run()
    runs.write("Look around")
    runs.run("by hand")

    run, person, again = runs.seen
    assert run == again == {"plugin": True, "sandbox": "", "reviewer": "workflow", "kind": "workflow"}
    # The message the person wrote is the one a sandbox's no holds for.
    assert person == {"plugin": False, "sandbox": person["sandbox"] or "missing", "reviewer": "normal_chat", "kind": ""}


def test_a_run_reads_the_same_instructions_as_the_person_writing_there(runs):
    """A run is a chat turn (F31): knowing that it is a run changes nothing the model reads."""
    runs.script(says("Nothing new."), says("Hello."))
    runs.run()
    runs.write("Hello")

    run, person = ([message.content for message in request if message.type == "system"] for request in runs.model.seen)
    assert run and run == person


CANVA = "Find my poster designs in Canva."


@pytest.fixture
def told(runs, monkeypatch):
    """What each turn told its model of the apps its message asks for, where the model can show an app's card."""
    from row_bot import agent

    graph, field, lines = agent.get_agent_graph, agent._apps_asked_field, []

    def with_setup_tool(*args: Any, **kwargs: Any) -> Any:
        found = graph(*args, **kwargs)
        agent._current_effective_tool_parent_names_var.set(("conversation_setup",))
        return found

    def noted(messages: list) -> Any:
        found = field(messages)
        lines.append(found.text)
        return found

    monkeypatch.setattr(agent, "get_agent_graph", with_setup_tool)
    monkeypatch.setattr(agent, "_apps_asked_field", noted)
    monkeypatch.setattr(agent, "_code_folder", lambda: "")
    return lines


@pytest.mark.parametrize("how", ["scheduled", "by hand"])
def test_a_run_is_never_told_to_show_an_apps_card(runs, told, how):
    """Nobody is there to press it, even right after the person asked for the app in the workflow's chat."""
    runs.tasks.update_task(runs.task["id"], prompts=[CANVA])
    runs.script(says("Nothing found."), says("Here is its card."), says("Nothing found."))

    runs.run(how)
    assert told and not any(told)

    told.clear()
    runs.write(CANVA)
    assert told[-1].startswith("APPS THIS MESSAGE ASKS FOR, NOT CONNECTED: Canva. ")

    told.clear()
    runs.run(how)
    assert told and not any(told)


@pytest.mark.parametrize("kind", ["watch", "goal", "wait", "resource", "linked"])
def test_a_turn_row_bot_starts_in_a_chat_isnt_told_the_persons_app(runs, told, kind):
    runs.use_model("conversation-a")
    runs.script(says("Here is its card."), says("It changed."))

    runs.write(CANVA, "conversation-a")
    assert told[-1].startswith("APPS THIS MESSAGE ASKS FOR, NOT CONNECTED: Canva. ")

    told.clear()
    runs.row_bot_starts(kind, "conversation-a")
    assert told and not any(told)
