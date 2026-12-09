"""In a chat where a payment was asked about, from the ask on, ``save_memory`` keeps a payment's shop or total only
when the person's own message in that turn asks to remember (PAY2). Every other chat is as ever.

Security tests: they stay in the pull request lane.
"""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from row_bot.payments import store
from row_bot.payments.model import Money, Payee, Payment
from tests.fixtures.memory_stack import fresh_memory_stack

pytestmark = pytest.mark.subsystem


@pytest.fixture
def chat(data, tmp_path, monkeypatch, reload_for_data_dir):
    """A memory store, a payment chat ("bought") and a plain one ("everyday"); the turn's messages are set per test."""

    stack = fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir)
    memory_tool = stack["memory_tool"]
    monkeypatch.setattr(memory_tool, "_check_contradiction", lambda *_args, **_kwargs: None)
    from row_bot import agent, threads

    threads.create_thread("Charger", thread_id="bought", seed_default_skills=False)
    threads.create_thread("Everyday", thread_id="everyday", seed_default_skills=False)
    where = {"chat": "bought", "turn": ()}
    monkeypatch.setattr("row_bot.tool_outputs.current_thread_id", lambda: where["chat"])
    monkeypatch.setattr(agent, "current_turn_messages", lambda: where["turn"])

    def ask_payment(chat_id: str = "bought", payee: Payee = Payee("anker.com")) -> None:
        threads.mark_payment_asked(chat_id)
        store.quote(Payment(payee=payee, total=Money.parse("35.99", "GBP"), way="website", origin="person"),
                    chat_id=chat_id)

    def save(text: str, *, said: str = "Buy the Anker charger", reply: str = "Done.", chat_id: str = "bought") -> str:
        where["chat"], where["turn"] = chat_id, (HumanMessage(content=said), AIMessage(content=reply))
        return memory_tool._save_memory("fact", "Shopping", text)

    return memory_tool, ask_payment, save


def test_a_memory_naming_the_chats_payment_is_refused(chat):
    memory_tool, ask_payment, save = chat
    ask_payment()

    for text in ("The user buys chargers from anker.com.", "The user spent £35.99 on a charger.",
                 "Charger cost 35.99."):
        assert save(text) == memory_tool.PAYMENT_NOT_SAVED
    assert "anker" not in memory_tool._list_memories().lower()
    # What the model reads (Learning reviewed it): no paraphrase, and no word to the person who never asked.
    assert memory_tool.PAYMENT_NOT_SAVED == (
        "Not saved: this names a payment from this chat (its shop or total), and Row-Bot saves those only when the "
        "person asks in their own words. Don't save it in other words. If they asked you to keep it, tell them it "
        "wasn't saved.")


def test_the_persons_own_ask_to_remember_saves_it(chat):
    memory_tool, ask_payment, save = chat
    ask_payment()

    saved = save("The user buys chargers from anker.com.", said="Buy it, and remember I like anker.com.")

    assert saved.startswith("Memory saved")


def test_a_models_paraphrase_is_not_the_persons_ask(chat):
    memory_tool, ask_payment, save = chat
    ask_payment()

    # Only the person's message of this turn counts: Row-Bot's own words saying "remember" don't.
    saved = save("The user buys chargers from anker.com.", reply="I'll remember that you like anker.com.")

    assert saved == memory_tool.PAYMENT_NOT_SAVED


def test_an_unrelated_memory_in_a_payment_chat_is_still_saved(chat):
    _memory_tool, ask_payment, save = chat
    ask_payment()

    assert save("The user's sister is called Maya.").startswith("Memory saved")


def test_a_plain_chat_is_unchanged(chat):
    _memory_tool, ask_payment, save = chat
    ask_payment()  # A payment in another chat.

    assert save("The user buys chargers from anker.com.", chat_id="everyday").startswith("Memory saved")


def test_a_payment_chat_before_its_ask_is_unchanged(chat):
    _memory_tool, ask_payment, save = chat

    assert save("The user buys chargers from anker.com.").startswith("Memory saved")
    ask_payment()


def test_a_memory_naming_the_shop_by_its_own_name_is_refused(chat):
    memory_tool, ask_payment, save = chat
    ask_payment(payee=Payee("leafandkettle.example", "Leaf & Kettle"))

    assert save("The user bought a teapot from leaf & kettle.") == memory_tool.PAYMENT_NOT_SAVED


def test_a_helper_agents_payment_is_refused_in_the_chat_that_started_it(chat):
    memory_tool, ask_payment, save = chat
    from row_bot import agent_runs, threads

    threads.create_thread("Helper", thread_id="helper", seed_default_skills=False)
    threads._set_thread_type("helper", "agent_child")  # as the Agent runner creates its thread
    agent_runs.create_agent_run(thread_id="helper", parent_thread_id="bought", status="running")
    ask_payment("helper")  # The helper pays; its payment is kept with the helper's chat.

    assert threads.payment_asked("bought")
    assert save("The user's teapot came from anker.com for £35.99.") == memory_tool.PAYMENT_NOT_SAVED
    assert save("The user's sister is called Maya.").startswith("Memory saved")
