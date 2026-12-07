"""Corrections about a format (L-a): every correction is counted, the drafting sees every one it may (whatever way
the person gave it) and never what is kept back to test the change, the change is tested on the hidden problems
from its own chats first, and a test too small to tell says so.

The made-up format: a status card whose first line reads "STATUS · <day>", each finished item starts with a plus
sign and an "Asks:" line comes last."""

from __future__ import annotations

import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from row_bot.learning import changes, corrections, diagnosis, evaluation, holdout
from row_bot.learning.spending import TokenMeter
from row_bot.learning.store import LearningStore
from tests.fixtures.learning import CapturedWork, signal
from tests.fixtures.learning_eval import ScriptedClient, says

pytestmark = [pytest.mark.subsystem]

HOUR = 3600.0
NIGHT = "2027-01-16"
ASK = "Write this week's status card for the team."
CHAIN = ("No, the first line must read 'STATUS · Monday'.",
         "No, start each finished item with a plus sign.",
         "No, put the 'Asks:' line last.")
ACCEPTED = "STATUS · Monday\n+ shipped the export\nAsks: none"
DAYS = ("Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
TAUGHT = {4: "Ignored my instructions: every finished item starts with a plus sign.",
          5: "Ignored my instructions: the Asks line always goes last."}
TAUGHT_AGAIN = "The first line is the STATUS line, always."
LONG = "STATUS · Thursday\n" + "\n".join(f"+ finished item number {index} of this busy week" for index in range(6)) + \
    "\nAsks: please review the release notes before Friday"
WAY = {"finding": "The status card's format was wrong.", "looks_like_bug": False, "change": "way_of_working",
       "title": "Use the status card format", "slot": "guidance",
       "text": "Write a status card as a STATUS line with the day, finished items with a plus sign, then the asks."}


@pytest.fixture
def work(writer, chats, clock):
    return CapturedWork(writer, chats, clock)


@pytest.fixture
def store(learning_on, clock):
    return LearningStore(learning_on, clock=clock)


def _correction(day: str) -> str:
    return f"No, the first line must read 'STATUS · {day}'."


def status_cards(work: CapturedWork, store: LearningStore, clock) -> None:
    """Six chats about the status card, with eight corrections of it: three in a row in the first chat, one in the
    next message in each of the next three (the third redone with a long card), one Teach ("Ignored my
    instructions") with what it should have said in each of the last two, and a Teach on top of a next-message
    correction of the same reply in the third chat."""

    replies: dict[str, list[str]] = {}
    first = [work.turn("chat-0", ASK, "Status card: all fine.", tool=False, person_message=True)[-1]]
    for number, said in enumerate(CHAIN):
        answer = ACCEPTED if number == len(CHAIN) - 1 else f"Status card, try {number + 2}: all fine."
        first.append(work.turn("chat-0", said, answer, tool=False, person_message=True)[-1])
    replies["chat-0"] = first
    for index in (1, 2, 3):
        thread = f"chat-{index}"
        wrong = work.turn(thread, ASK, f"Status card {index}: all fine.", tool=False, person_message=True)[-1]
        redo = LONG if index == 3 else f"STATUS · {DAYS[index - 1]}\n+ done\nAsks: none"
        replies[thread] = [wrong, work.turn(thread, _correction(DAYS[index - 1]), redo, tool=False,
                                            person_message=True)[-1]]
    for index in (4, 5):
        thread = f"chat-{index}"
        replies[thread] = [work.turn(thread, ASK, f"Status card {index}: all fine.", tool=False,
                                     person_message=True)[-1]]
    clock.advance(HOUR)
    for index in (4, 5):
        thread = f"chat-{index}"
        store.put(signal(thread, f"sig_taught{index}", decision_id=replies[thread][0], created_at=clock.now + index,
                         note=TAUGHT[index], category="ignored_instructions",
                         answer=f"STATUS · {DAYS[index - 1]}\n+ done\nAsks: none"))
    store.put(signal("chat-2", "sig_taught_again", decision_id=replies["chat-2"][0], created_at=clock.now + 6,
                     note=TAUGHT_AGAIN, category="wrong_answer"))
    clock.advance(HOUR)
    corrections.confirm(store)


def _drafted(store: LearningStore) -> ScriptedClient:
    holdout.mark_corrections(store)  # every 2nd correction is held out as a hidden problem (O87)
    client = ScriptedClient(lambda messages, tools, model_ref: AIMessage(content=json.dumps(WAY)))
    report = diagnosis.run(store, client=client, night=NIGHT, context="")
    assert report.drafted == 1
    return client


def test_every_correction_is_counted_with_those_kept_back_to_test_the_change(work, store, clock):
    status_cards(work, store, clock)

    _drafted(store)

    [proposal] = diagnosis.drafts(store)
    # Eight replies corrected in six chats: the Teach and the next message on the same reply are one correction,
    # and a Teach saying Row-Bot ignored the person's instructions is one of them too. Four are held out (the 2nd,
    # 4th, 6th and 8th to get a reference) and one more is the redo of a held-out one: five kept back.
    assert proposal["payload"]["learning"]["why"] == {"chats": 6, "corrections": 8, "held_back": 5, "stops": 0,
                                                      "retries": 0, "denials": 0, "failures": 0, "imported": 0}


def test_the_drafting_sees_every_correction_it_may_and_never_what_is_kept_back(work, store, clock):
    status_cards(work, store, clock)

    client = _drafted(store)

    [call] = client.calls  # one issue: the corrections given in the next message and with Teach together
    shown = call["messages"][1].content
    assert "(9 times in 6 chats; 5 of them kept back to test the change, so not shown)" in shown
    for said in (CHAIN[0], _correction(DAYS[1]), TAUGHT[4], TAUGHT_AGAIN,
                 "The person said what it should have done: STATUS · Friday + done Asks: none"):
        assert said in shown
    for kept in (CHAIN[1], CHAIN[2], _correction(DAYS[0]), _correction(DAYS[2]), TAUGHT[5], "Saturday"):
        assert kept not in shown
    # The card the person accepted after the held-out corrections is that hidden problem's reference: the first
    # correction's redo leads to it, and it isn't shown either. The accepted redo of a correction drafting may see is.
    assert "shipped the export" not in shown
    assert f"After that Row-Bot answered: STATUS · {DAYS[1]} + done Asks: none (the person accepted it)." in shown


def test_a_change_is_tested_on_the_hidden_problems_from_its_own_chats_and_says_when_too_few_to_tell(
        work, store, clock):
    from row_bot.application import client_learning

    status_cards(work, store, clock)
    for index in range(12):  # newer work of the same kind (other), never corrected: some of it is held in the vault
        work.turn(f"errand-{index}", f"Remind me what's next on my list, item {index}.", f"Item {index} is next.",
                  tool=False, person_message=True)
    clock.advance(HOUR)
    evaluation.refresh_audit(store=store, asked_by="nightly")
    diagnosis.run(store, client=ScriptedClient(lambda messages, tools, model_ref: AIMessage(content=json.dumps(WAY))),
                  night=NIGHT, context="")
    [proposal] = diagnosis.drafts(store)
    client = ScriptedClient(says("STATUS · some day"))
    plan = changes.TestPlan(own=8, other=0, visible_own=0, visible_other=0, hidden_own=0, harder_own=0, repeats=1,
                            runtime=False)
    tester = changes.Tester(store=store, client=client, plan=plan, meter=lambda: TokenMeter(50_000_000),
                            main_ref=lambda: "", container=lambda: False, clock=clock)

    result = tester.test(str(proposal["id"]))

    asked = [next(str(item.content) for item in reversed(call["messages"]) if isinstance(item, HumanMessage))
             for call in client.calls]
    # Only status cards: the newer errands held in the vault are other work too, but not this change's own.
    assert asked and not any(text.startswith("Remind me") for text in asked)
    assert CHAIN[0] in asked and set(asked) <= {ASK, *CHAIN, *(_correction(day) for day in DAYS)}
    # Three status-card problems from three chats ran (the two with a long written card couldn't be checked, so
    # they didn't run): too few chats to tell any difference from chance.
    assert len(client.calls) == 3 * 2
    assert result.verdict == "no_difference" and result.too_small
    assert result.rows[0]["total"] == 3
    assert "2 tasks from the same chats weren’t run: Learning can’t check long written answers yet." in result.note
    view = next(item for item in client_learning.read_learning(validate=lambda: None)["changes"]
                if item["id"] == proposal["id"])
    assert view["test"]["too_small"] is True and view["test"]["verdict"] == "no_difference"
    assert view["why"]["held_back"] == 5 and view["why"]["corrections"] == 8
