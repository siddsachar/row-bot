"""A sandbox's approval, asked in the host's chat (SB5), is the person's decision about the sandbox's action,
not about one of Row-Bot's own: denying it records no approval and no approval_denied signal in Learning."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from langchain_core.tools import tool

from row_bot.learning import capture
from row_bot.learning.store import LearningStore
from row_bot.sandbox_chat import Exchange, Waiting
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = [pytest.mark.integration, pytest.mark.platform]  # the writer thread across real turns


class _Sandbox:
    """One running sandbox whose chat waits on sending an email."""

    def __init__(self) -> None:
        self.resolved: list[tuple] = []

    def waiting(self, chat: str = "") -> list[Waiting]:
        return [] if self.resolved else [Waiting("appr-1", "approval", "Send an email", "To a customer", "chat-1")]

    def approval(self, approval_id: str) -> dict:
        return {"nonce": "n" * 32, "revision": "3", "action_label": "Send an email", "summary": "To a customer",
                "question": "", "questions": []}

    def resolve(self, approval_id: str, view: dict, *, approve: bool, answers=None) -> None:
        self.resolved.append((approval_id, approve))

    def follow(self, chat: str, seconds: float = 0) -> Exchange:
        return Exchange(chat, "I won't send it.")


def test_denying_a_sandboxs_approval_is_no_denial_of_row_bots_own(learning_dir, monkeypatch):
    from row_bot import sandbox_chat, sandboxes
    from row_bot.tools import browser_tool

    box = SimpleNamespace(sandbox_id="box-1", name="Demo", status="running")
    chats = _Sandbox()
    monkeypatch.setattr(sandboxes, "get", lambda _sandbox_id: box)
    monkeypatch.setattr(sandbox_chat, "signed_in", lambda _sandbox_id, act: act(chats))

    @tool
    def sandbox(action: str, sandbox: str, approval: str) -> str:
        """A sandbox."""
        return browser_tool.sandbox(action, sandbox=sandbox, approval=approval)

    model = ScriptedModel(responses=[asks(call("sandbox", "s1", action="answer", sandbox="box-1", approval="appr-1")),
                                     says("You denied it, so the sandbox didn't send the email.")], seen=[])
    turns = AgentTurns(monkeypatch, model, [sandbox])
    events = turns.send("Answer what the Demo sandbox waits on")
    [interrupts] = [payload for kind, payload in events if kind == "interrupt"]
    [card] = interrupts
    assert card["questions"][0]["header"] == "Sandbox"
    deny = {"row_bot_answer": "answered", "answers": [{"choices": [1], "other": ""}]}
    list(turns.agent.resume_stream_agent([], turns.config, True, interrupt_ids=[card["__interrupt_id"]],
                                         resume_values={card["__interrupt_id"]: deny}))

    assert chats.resolved == [("appr-1", False)], "the person's Deny went to the sandbox"
    assert capture.flush(10)
    store = LearningStore(learning_dir)
    assert store.find("episode"), "the turn itself was captured"
    assert store.find("decision", subkind="approval") == []
    assert [signal for signal in store.find("signal") if signal.kind == "approval_denied"] == []
