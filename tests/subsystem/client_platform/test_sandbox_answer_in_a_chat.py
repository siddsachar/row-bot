"""A sandbox's approval answered in the person's own chat: the Agent's real graph in real turns of the platform, with
a fake of the sandbox's client, whose own record is what counts."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.contracts.client_platform.test_headless_lifecycle import platform, submit  # noqa: F401
from tests.helpers.stored_text import files_holding

pytestmark = pytest.mark.subsystem


class _Sandbox:
    """What the sandbox records: its one request, waiting until its own route takes an answer (a new nonce a read)."""

    def __init__(self) -> None:
        self.record = "pending"
        self.reads = 0
        self.asks: dict = {}  # More of what its card shows.

    def waiting(self, _chat: str = "") -> list:
        return [SimpleNamespace(approval_id="appr-1", chat="chat-1")]

    def standing(self) -> dict:
        from row_bot.sandbox_chat import SandboxChatError

        raise SandboxChatError("The sandbox didn't answer.")  # So it can't be used for the person: their own card.

    def approval(self, _approval_id: str) -> dict:
        self.reads += 1
        return {"id": "appr-1", "revision": "0", "nonce": f"nonce-{self.reads}", "action_digest": "digest",
                "action_label": "workspace_delete_file", "reason": "Delete file: 'notes-552.txt'", **self.asks}

    def resolve(self, _approval_id: str, view: dict, *, approve: bool, answers=None, level: str = "") -> None:
        from row_bot.sandbox_chat import NoLongerWaiting

        if self.record != "pending":
            raise NoLongerWaiting()
        assert view["nonce"] == f"nonce-{self.reads}", "answered with the nonce just read"
        self.record = "approved" if approve else "denied"

    def follow(self, chat: str):
        return SimpleNamespace(chat=chat, reply=f"My record says {self.record}.", waiting=[], working=False)


@pytest.fixture
def asked(platform, monkeypatch, request):  # noqa: F811
    """(the sandbox, this chat's waiting cards as a function), once a turn here asked the person."""
    from langchain_core.tools import tool

    from row_bot import agent, sandbox_chat, sandbox_use, sandboxes
    from row_bot.tools import browser_tool
    from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

    monkeypatch.setattr(sandbox_use, "_TOLD_NO", {})  # Every test's message has the same id here.
    box = _Sandbox()
    box.asks = getattr(request, "param", {})
    monkeypatch.setattr(sandboxes, "get", lambda _id: SimpleNamespace(sandbox_id="box-1", name="Demo",
                                                                      status="running"))
    monkeypatch.setattr(sandbox_chat, "signed_in", lambda _id, act: act(box))
    monkeypatch.setattr("row_bot.application.client_platform._denied_reply", lambda *_args: "")

    @tool
    def sandbox(action: str, sandbox: str, approval: str) -> str:
        """A sandbox."""
        return browser_tool.sandbox(action, sandbox=sandbox, approval=approval)

    model = ScriptedModel(responses=[asks(call("sandbox", "s1", action="answer", sandbox="box-1", approval="appr-1")),
                                     says("That's what the sandbox did.")], seen=[])
    AgentTurns(monkeypatch, model, [sandbox], thread_id="conversation-a")
    submit(platform, SimpleNamespace(stream=agent.stream_agent, resume=agent.resume_stream_agent))

    def cards() -> list[str]:
        from row_bot.tasks import _get_conn

        for handle in platform.registry.active("conversation-a"):
            assert handle.producer_done.wait(10)
        with _get_conn() as conn:
            return [str(row[0]) for row in conn.execute("SELECT id FROM approval_requests WHERE status = 'pending' "
                                                        "AND source_thread_id = 'conversation-a'")]

    return SimpleNamespace(box=box, cards=cards, model=model)


def _said(platform) -> str:  # noqa: F811
    return " ".join(str(block.get("text") or "") for row in platform.snapshot("conversation-a")["rows"]
                    for block in row["blocks"])


@pytest.mark.parametrize(("decision", "record"), [("approve", "approved"), ("reject", "denied")])
def test_one_answer_here_is_the_sandboxs_own_record_even_after_the_card_was_read_again(
        asked, platform, decision, record):  # noqa: F811
    [card] = asked.cards()
    for _reload in range(2):
        shown = platform.get_approval(card)
        assert shown["reason"] == "Delete file: 'notes-552.txt'" and shown["sandbox"]["name"] == "Demo"
    assert asked.box.record == "pending"

    platform._resolve_approval(card, {"decision": decision})

    assert asked.cards() == [], "one answer, one card"
    assert asked.box.record == record
    [*_, last] = asked.model.seen
    assert f"My record says {record}." in str(last[-1].content)


CHANGE = "Changes notes.txt (+1 −1)\n@@ -1 +1 @@\n-zebra-kumquat\n+Tea"


@pytest.mark.parametrize("asked", [{"action_label": "workspace_write_file", "question": "Replace notes.txt in the workspace?",
                                    "reason": "Row-Bot will overwrite notes.txt.", "changes": [CHANGE]}], indirect=True)
def test_a_sandboxs_file_card_shows_its_change_here_and_keeps_none_of_it(asked, platform, tmp_path):  # noqa: F811
    [card] = asked.cards()

    assert platform.get_approval(card, whole=True)["changes"] == [CHANGE]
    assert files_holding(b"zebra-kumquat", tmp_path) == []

    platform._resolve_approval(card, {"decision": "approve"})
    assert asked.cards() == [] and asked.box.record == "approved"


@pytest.mark.parametrize("asked", [{"changes": [CHANGE]}], indirect=True)
def test_a_sandboxs_file_card_from_before_a_restart_is_asked_again(asked, platform):  # noqa: F811
    from row_bot import waiting_changes

    [card] = asked.cards()
    waiting_changes._WAITING.clear()

    platform._resolve_approval(card, {"decision": "approve"})

    assert asked.cards() == [] and asked.box.record == "pending"
    assert "couldn't show what appr-1 changes" in str(asked.model.seen[-1][-1].content)


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_one_already_answered_in_its_own_window_is_never_said_to_be_answered_here(
        asked, platform, decision):  # noqa: F811
    [card] = asked.cards()
    asked.box.record = "approved"

    platform._resolve_approval(card, {"decision": decision})

    assert asked.cards() == [] and asked.box.record == "approved"
    [*_, last] = asked.model.seen
    told = str(last[-1].content)
    assert '"Demo" sandbox waits on no appr-1 now' in told and "Approval:" not in told
    assert "You said no" not in _said(platform)


@pytest.mark.parametrize(("inner", "expected"), [
    ({"price": {"status": "known", "low_usd": 0.4, "high_usd": 0.4, "basis": "list price"}},
     lambda card: card["price"] == {"status": "known", "low_usd": 0.4, "high_usd": 0.4, "basis": "list price"}),
    ({"risk_class": "high"}, lambda card: card["risk_class"] == "high"),
    ({"folder": "my-project"}, lambda card: card["folder"] == "my-project"),
    ({"setting_change": {"label": "Backups", "before": "On", "after": "Off", "where": "", "href": ""}},
     lambda card: "Backups: On → Off" in card["reason"]),
    ({"memory_text": "Ann's birthday is 3 May."}, lambda card: "Ann's birthday is 3 May." in card["reason"]),
    ({"x_post": {"username": "acme", "text": "We are live!", "target_url": "", "media": [{"name": "a.png"}]}},
     lambda card: "@acme" in card["reason"] and "We are live!" in card["reason"] and "a.png" in card["reason"]),
    ({"file_changes": True}, lambda card: card["file_changes"] is True),
], ids=["price", "risk", "folder", "setting", "memory", "post", "file changes"])
def test_a_sandboxs_card_here_says_all_its_own_card_says(inner, expected):
    """What the sandbox's card adds to its reason is on the card the person answers here too."""
    from row_bot.application.approval_projection import project_approval_context
    from row_bot.tools.browser_tool import _sandbox_approval

    view = {"action_label": "generate_image", "reason": "Make a picture.", "question": "Make a picture?", **inner}

    assert expected(project_approval_context(_sandbox_approval(SimpleNamespace(name="Demo"), view)))
