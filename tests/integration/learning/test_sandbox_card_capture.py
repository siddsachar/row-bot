"""A sandbox's approval, asked in the host's chat on the person's own card (SB5), is their decision about the
sandbox's action, not one of Row-Bot's own: denying it records no approval and no approval_denied signal in
Learning, and approving it is no approval of Row-Bot's own either. Nor is letting Row-Bot use the sandbox, or not."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from langchain_core.tools import tool

from row_bot.learning import capture
from row_bot.learning.store import LearningStore
from row_bot.sandbox_chat import Exchange, SandboxChatError, Waiting
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = [pytest.mark.integration, pytest.mark.platform]  # the writer thread across real turns


class _Sandbox:
    """One running sandbox whose chat waits on sending an email."""

    def __init__(self, asks_first: bool) -> None:
        self.resolved: list[tuple] = []
        self.asks_first = asks_first

    def standing(self) -> dict:
        if not self.asks_first:
            raise SandboxChatError("The sandbox didn't answer.")  # So each thing it waits on is the person's card.
        return {"connections": [], "waiting": [{"id": "appr-1", "what": "Send an email"}], "payment": False}

    def waiting(self, chat: str = "") -> list[Waiting]:
        return [] if self.resolved else [Waiting("appr-1", "approval", "Send an email", "To a customer", "chat-1")]

    def approval(self, approval_id: str) -> dict:
        # A new nonce on every read, as its real route gives it.
        return {"nonce": uuid.uuid4().hex, "revision": "3", "action_label": "Send an email", "reason": "To a customer",
                "question": "", "questions": []}

    def resolve(self, approval_id: str, view: dict, *, approve: bool, answers=None, level: str = "") -> None:
        self.resolved.append((approval_id, approve))
        self.level = level

    def follow(self, chat: str, seconds: float = 0) -> Exchange:
        return Exchange(chat, "I won't send it.")


@pytest.mark.parametrize(("asks_first", "approved"), [(False, False), (False, True), (True, True)])
def test_a_sandboxs_approval_is_the_persons_and_no_decision_of_row_bots_own(learning_dir, monkeypatch, asks_first,
                                                                            approved):
    from row_bot import sandbox_chat, sandboxes
    from row_bot.tools import browser_tool

    box = SimpleNamespace(sandbox_id="box-1", name="Demo", status="running")
    chats = _Sandbox(asks_first)
    monkeypatch.setattr(sandboxes, "get", lambda _sandbox_id: box)
    monkeypatch.setattr(sandbox_chat, "signed_in", lambda _sandbox_id, act: act(chats))

    @tool
    def sandbox(action: str, sandbox: str, approval: str, decision: str) -> str:
        """A sandbox."""
        return browser_tool.sandbox(action, sandbox=sandbox, approval=approval, decision=decision)

    model = ScriptedModel(responses=[asks(call("sandbox", "s1", action="answer", sandbox="box-1", approval="appr-1",
                                               decision="approve")),
                                     says("Done.")], seen=[])
    turns = AgentTurns(monkeypatch, model, [sandbox])
    events = turns.send("Answer what the Demo sandbox waits on")
    [interrupts] = [payload for kind, payload in events if kind == "interrupt"]
    [card] = interrupts
    assert card["sandbox"]["name"] == "Demo" and card["person_only"] is True
    assert ("Let Row-Bot use" in card["question"]) is asks_first
    turns.answer(approved, events)  # The person's Approve or Deny on the card, bound to it by the chat

    assert chats.resolved == [("appr-1", approved)], "the person's answer went to the sandbox"
    assert chats.level == "approve", "held to this chat's level"
    assert capture.flush(10)
    store = LearningStore(learning_dir)
    assert store.find("episode"), "the turn itself was captured"
    assert store.find("decision", subkind="approval") == []
    assert [signal for signal in store.find("signal") if signal.kind == "approval_denied"] == []
