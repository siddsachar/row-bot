"""A chat's turns from the one a payment was first asked in give memory and Proactive nothing (PAY2); earlier
turns, and every chat without a payment, are read as ever. Memory extraction, Dream Cycle and wiki sync all read
through ``memory_extraction._get_thread_messages``."""

# ruff: noqa: F401, F811 -- imported pytest fixtures are requested by name.

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from tests.contracts.client_platform.test_headless_lifecycle import platform

pytestmark = pytest.mark.subsystem


def _context(turn_id: str, began: datetime):
    from row_bot import turn_context

    values = turn_context.TurnContextValues(now=began, fields=(), memories=(), recall_block=lambda _memories: "")
    return turn_context.build_message(turn_id=turn_id, values=values, baseline=turn_context.Baseline(),
                                      summary_marker="")


def _turn(number: int, said: str, began: datetime) -> list:
    return [HumanMessage(id=f"h{number}", content=said), _context(f"t{number}", began),
            AIMessage(id=f"a{number}", content="Noted.")]


def _chat(chat_id: str, *, payment: bool) -> None:
    """Three turns: one an hour before the payment ask, the asking turn, and one after it."""
    from row_bot import threads

    # Read now, not at import: the ask is marked at the real time, and a long suite reaches this test over an hour
    # after collecting it (the Linux nightly).
    now = datetime.now().astimezone()
    threads.create_thread("Charger", thread_id=chat_id, seed_default_skills=False)
    assert threads.append_checkpoint_messages(chat_id, [
        *_turn(1, "My sister is called Maya.", now - timedelta(hours=1)),
        *_turn(2, "Buy the Anker charger for her.", now - timedelta(minutes=1))])
    if payment:
        threads.mark_payment_asked(chat_id)
    assert threads.append_checkpoint_messages(chat_id, _turn(3, "It goes to 4 Elm Road.", now + timedelta(hours=1)))


def test_memory_reads_only_the_turns_before_the_payment(platform):
    from row_bot import memory_extraction

    _chat("bought", payment=True)
    _chat("everyday", payment=False)

    def said(chat_id: str) -> list[str]:
        return [item["content"] for item in memory_extraction._get_thread_messages(chat_id) if item["role"] == "user"]

    assert said("bought") == ["My sister is called Maya."]
    assert said("everyday") == ["My sister is called Maya.", "Buy the Anker charger for her.",
                                "It goes to 4 Elm Road."]


def test_proactive_reads_only_the_turns_before_the_payment(platform):
    from row_bot.proactive.sources import ChatSource

    _chat("bought", payment=True)
    _chat("everyday", payment=False)

    assert [line.text for line in ChatSource().lines("bought")] == ["My sister is called Maya."]
    assert len(ChatSource().lines("everyday")) == 3
