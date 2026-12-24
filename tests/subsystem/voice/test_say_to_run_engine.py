"""Say to run in Row-Bot Voice's engine: a phrase said alone starts its item; anything else is the person's words.

Fake speech, host and socket, as in test_duplex_engine; nothing sleeps or touches the network.
"""
from __future__ import annotations

import pytest

from row_bot.voice.engine.session import TurnOutcome
from tests.subsystem.voice.test_duplex_engine import Rig, run
from tests.subsystem.voice.test_duplex_progress import _heard, _tool

pytestmark = pytest.mark.subsystem

STARTED = TurnOutcome("phrase", speakable="Starting Morning brief.")
CARD = {"approval_id": "wf-card-1", "voice": True, "fallback": "Move / rename file?",
        "card": {"action_label": "workspace_move_file", "question": ""}}


def _rig(*said: str) -> Rig:
    rig = Rig(*said)
    rig.host.phrases = {"morning brief": STARTED}
    return rig


@pytest.mark.parametrize("said", ["Morning brief.", "Hey Row-Bot, morning brief please", "MORNING BRIEF!"])
def test_a_phrase_said_alone_starts_its_workflow_and_says_one_fixed_line(said):
    async def scenario():
        rig = _rig(said)
        await rig.session.start()
        await rig.say()
        assert rig.host.ran == ["morning brief"]
        assert rig.host.turns == []  # The voice chat gets no turn: the run is in the workflow's own chat.
        assert rig.tts.spoken == ["Starting Morning brief."]
        await _heard(rig)
        assert rig.link.states()[-1] == "listening"
        await rig.session.close()
    run(scenario())


@pytest.mark.parametrize("said", ["Can you run morning brief later?", "Morning brief tomorrow at nine"])
def test_a_phrase_inside_a_sentence_goes_to_the_agent(said):
    async def scenario():
        rig = _rig(said)
        await rig.session.start()
        await rig.say()
        assert rig.host.ran == [] and rig.host.turns == [said]
        await rig.session.close()
    run(scenario())


def test_a_phrase_said_over_row_bots_voice_goes_on_as_words():
    async def scenario():
        rig = _rig("What's new?", "Morning brief.")
        await rig.session.start()
        await rig.say()
        rig.answer("Here is a long answer. ", "It goes on for a while. ", done=False)
        await rig.session.idle()
        await rig.say()  # Said while Row-Bot talks: it could be its own words heard back.
        assert rig.host.ran == []
        assert rig.host.turns == ["What's new?", "Morning brief."]
        await rig.session.close()
    run(scenario())


def test_end_voice_wins_over_a_phrase():
    async def scenario():
        rig = _rig("End voice.")
        rig.host.phrases["end voice"] = STARTED  # A phrase that slipped past the save's guard never fires.
        await rig.session.start()
        await rig.say()
        assert rig.host.ran == [] and rig.link.of("end") == [{"type": "end"}]
        await rig.session.close()
    run(scenario())


def test_a_yes_answers_the_waiting_card_before_any_phrase():
    async def scenario():
        rig = _rig("Tidy my files", "Yes.")
        rig.host.phrases["yes"] = STARTED
        await rig.session.start()
        await rig.say()
        _tool(rig, "workspace_move_file", "call-1")
        await _heard(rig)
        rig.session.agent_event("interrupt", {**CARD, "approval_id": "chat-card"}, "pass-1")
        rig.session.agent_event("finished", "waiting_approval", "pass-1")
        await rig.session.idle()
        await rig.session.control({"type": "approval_title", "approval_id": "chat-card", "title": "Move a file?"})
        await _heard(rig)
        await rig.say()
        assert rig.host.approvals == [("chat-card", True)] and rig.host.ran == []
        await rig.session.close()
    run(scenario())


def test_a_skill_phrase_becomes_this_chats_turn():
    async def scenario():
        rig = _rig("Plan my trip")
        rig.host.phrases["plan my trip"] = TurnOutcome("submitted")
        await rig.session.start()
        await rig.say()
        assert rig.host.ran == ["plan my trip"] and rig.host.turns == []
        assert rig.link.states()[-1] == "thinking"  # Its answer is spoken as any turn's is.
        rig.answer("Where to?")
        await rig.session.idle()
        assert rig.tts.spoken == ["Where to?"]
        await rig.session.close()
    run(scenario())


def test_a_phrase_started_runs_card_is_said_once_and_a_spoken_yes_answers_it():
    async def scenario():
        rig = _rig("Morning brief.", "Yes.")
        await rig.session.start()
        await rig.say()
        await _heard(rig)
        # The run, in the workflow's own chat, stops at a card; its own words are never spoken here.
        rig.session.workflow_event("Morning brief", "token", "Checking your calendar")
        rig.session.workflow_event("Morning brief", "interrupt", CARD)
        rig.session.workflow_event("Morning brief", "interrupt", CARD)  # The same card again: said once.
        rig.session.workflow_event("Morning brief", "finished", "waiting_approval")
        await rig.session.idle()
        await rig.session.control({"type": "approval_title", "approval_id": "wf-card-1", "title": "Move a file?"})
        await rig.session.idle()
        said = "Morning brief is waiting for your OK. Move a file? Say yes or no, or tap the card."
        assert rig.tts.spoken == ["Starting Morning brief.", said]
        assert rig.link.of("approval")[-1] == {"type": "approval", "approval_id": "wf-card-1", "voice": True,
                                               "card": CARD["card"], "workflow": "Morning brief"}
        await _heard(rig)
        await rig.say()
        assert rig.host.approvals == [("wf-card-1", True)]  # Through the same path as a card of this chat.
        assert rig.host.turns == []
        assert rig.link.of("approval")[-1] == {"type": "approval", "approval_id": ""}
        await rig.session.close()
    run(scenario())


def test_the_voice_chats_own_run_going_on_leaves_a_workflow_card_waiting():
    async def scenario():
        rig = _rig("Morning brief.", "What's the time?")
        await rig.session.start()
        await rig.say()
        await _heard(rig)
        rig.session.workflow_event("Morning brief", "interrupt", CARD)
        await rig.session.idle()
        await rig.session.control({"type": "approval_title", "approval_id": "wf-card-1", "title": "Move a file?"})
        await _heard(rig)
        await rig.say()
        rig.answer("It's nine.")  # This chat's run: the workflow's card still waits.
        await rig.session.idle()
        assert rig.link.of("approval")[-1]["approval_id"] == "wf-card-1"
        # The workflow run went on (a tap on its card): its card no longer waits.
        rig.session.workflow_event("Morning brief", "tool_call", {"tool": "workspace_move_file", "id": "c"})
        await rig.session.idle()
        assert rig.link.of("approval")[-1] == {"type": "approval", "approval_id": ""}
        await rig.session.close()
    run(scenario())


def test_a_workflow_card_waits_while_this_chats_card_is_asked_about_then_is_said():
    async def scenario():
        rig = _rig("Tidy my files")
        await rig.session.start()
        await rig.say()
        _tool(rig, "workspace_move_file", "call-1")
        await _heard(rig)
        rig.session.agent_event("interrupt", {**CARD, "approval_id": "chat-card"}, "pass-1")
        rig.session.agent_event("finished", "waiting_approval", "pass-1")
        rig.session.workflow_event("Morning brief", "interrupt", CARD)
        await rig.session.idle()
        assert rig.link.of("approval")[-1]["approval_id"] == "chat-card"
        rig.session.agent_event("token", "Moved.", "pass-1")  # Answered by a tap: this chat's run goes on.
        rig.session.agent_event("done", None, "pass-1")
        await rig.session.idle()
        assert rig.link.of("approval")[-1]["approval_id"] == "wf-card-1"
        await rig.session.close()
    run(scenario())
