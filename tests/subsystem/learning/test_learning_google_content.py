"""Learning keeps nothing of Google's data (A1, Google's Workspace AI Tools Addendum): a chat records nothing from the
moment a Google tool returns in it, the turn that read it included; the past-chat import never reads a chat holding a
Google tool's result, marked or not; and what Learning captured from such a chat before 5.6 is dropped by the next
maintenance, with nothing derived from it left to train. Privacy: these stay in the pull request lane."""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from row_bot import google_content, threads  # noqa: F401 - bind threads to the session's folder first
from row_bot.learning import past_chats, scope
from row_bot.learning.store import LearningStore
from row_bot.learning.training import dataset, recipes
from tests.fixtures.learning import CapturedWork, all_blob_text, all_record_text, save_learning_settings
from tests.subsystem.client_protocol.test_settings_snapshot_api import api

# ruff: noqa: F401, F811 -- the imported pytest fixture is requested by name.

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]  # the capture writer's blob files

MAIL = "From Amy: the Q1 travel line went up 12% because of the offsite."


def _request(text: str, number: int = 1) -> list:
    return [SystemMessage(content="You are Row-Bot.", id="sys"), HumanMessage(content=text, id=f"h{number}")]


def _gmail_read(turn, writer, number: int) -> AIMessage:
    step = AIMessage(content="", id=f"a-read-{number}",
                     tool_calls=[{"id": f"g{number}", "name": "search_gmail", "args": {"query": "from:amy"}}])
    writer.model_call(turn, messages=_request("What did Amy say?", number), response=step)
    writer.tool_call(turn, call=step.tool_calls[0],
                     result=ToolMessage(content=MAIL, tool_call_id=f"g{number}", name="search_gmail"))
    return step


def test_a_chat_records_nothing_from_the_turn_google_returned_in_and_keeps_what_came_before(
        writer, chats, clock, learning_on):
    work = CapturedWork(writer, chats, clock)
    before = work.turn("chat-1", "What is six times seven?", "It is 42.")
    turn = writer.begin_turn(thread_id="chat-1", surface="normal_chat", person_message=True)
    step = _gmail_read(turn, writer, 2)
    writer.drain()
    chats.read_google("chat-1")  # Google's tool returned: the chat is marked
    writer.model_call(turn, messages=[*_request("What did Amy say?", 2), step], response=AIMessage(content=MAIL))
    writer.end_turn(turn, "completed")
    after = writer.begin_turn(thread_id="chat-1", surface="normal_chat", person_message=True)
    writer.model_call(after, messages=_request("Thanks", 3), response=AIMessage(content="You're welcome.", id="a3"))
    writer.end_turn(after, "completed")
    writer.drain()

    store = LearningStore(learning_on)
    assert sorted(item.id for item in store.find("decision", subkind="model_call")) == sorted(before)
    assert [item.tool_name for item in store.find("decision", subkind="tool_call")] == ["calculate"]
    assert MAIL not in all_blob_text(learning_on) and MAIL not in all_record_text(learning_on)
    assert scope.check("chat-1", lookup=chats, store=store) == scope.ScopeDecision(False, scope.GOOGLE_CHAT)
    compiled = dataset.compile_dataset(store, recipes.load("16gb"), lookup=chats, refresh_vault=False)
    assert MAIL not in str(compiled)


class _PastChats:
    """Saved conversations for the import: each created ten days ago, read whole."""

    def __init__(self, now: float, chats: dict[str, list]) -> None:
        self.now, self.chats = now, chats

    def conversations(self, since: float) -> list[tuple[str, float]]:
        return [(thread, self.now - 10 * 86_400) for thread in self.chats]

    def messages(self, thread_id: str) -> list:
        return list(self.chats[thread_id])

    def fork_source(self, thread_id: str) -> str:
        return ""

    def window_start(self, thread_id: str, since: float, created_at: float) -> tuple[int, float]:
        return 0, created_at


def test_the_past_chat_import_reads_no_chat_holding_a_google_result_marked_or_not(learning_on, clock, chats):
    save_learning_settings(learning_on, enabled=True, sources={"past_chats": True})
    read = AIMessage(content="", id="a1", tool_calls=[{"id": "g1", "name": "get_gmail_thread", "args": {}}])
    from_google = [HumanMessage(content="What did Amy say?", id="h1"), read,
                   ToolMessage(content=MAIL, tool_call_id="g1", name="get_gmail_thread", id="t1"),
                   AIMessage(content=MAIL, id="a2")]
    plain = [HumanMessage(content="What day is it?", id="h2"), AIMessage(content="Friday.", id="a3")]
    chats.chat("from-5-5").chat("marked").chat("open")
    chats.read_google("marked")
    source = _PastChats(clock(), {"from-5-5": from_google, "marked": from_google, "open": plain})
    store = LearningStore(learning_on, clock=clock)

    progress = past_chats.run_import(store=store, source=source, lookup=chats, clock=clock,
                                     busy=lambda: False, wait=lambda _seconds: None)

    assert progress == past_chats.ImportProgress(total=3, done=3, state="ready")
    assert {item.thread_id for item in store.find("episode")} == {"open"}
    assert MAIL not in all_blob_text(learning_on) and MAIL not in all_record_text(learning_on)


def test_what_learning_captured_from_a_google_chat_before_5_6_goes_at_maintenance(
        writer, chats, clock, learning_on):
    work = CapturedWork(writer, chats, clock)
    work.turn("open", "What is six times seven?", "It is 42.")
    chats.chat("old-mail")  # captured before chats were marked: only its tool's name says it read Google
    turn = writer.begin_turn(thread_id="old-mail", surface="normal_chat", person_message=True)
    _gmail_read(turn, writer, 1)
    writer.end_turn(turn, "completed")
    writer.drain()
    store = LearningStore(learning_on)
    assert store.owned_by("old-mail")

    removed = google_content.keep_within_retention()

    assert removed["learning_chats"] == 1
    assert store.owned_by("old-mail") == [] and store.owned_by("open")
    assert MAIL not in all_blob_text(learning_on) and MAIL not in all_record_text(learning_on)
    assert google_content.keep_within_retention()["learning_chats"] == 0  # nothing left to drop


def test_a_google_chat_says_why_learning_does_not_use_it(api, monkeypatch):
    from tests.fixtures.learning import FakeThreads

    client, headers, data, _ = api
    chats = FakeThreads().chat("mail").chat("open")
    chats.read_google("mail")
    monkeypatch.setattr(scope, "SavedThreads", lambda: chats)
    save_learning_settings(data, enabled=True)

    response = client.get("/api/v1/learning/conversations/mail", headers=headers)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "conversation_id": "mail", "state": "not_used",
        "reason": "Learning doesn’t use a chat from the moment Google’s mail, events, files or tasks come into it."}
    assert client.get("/api/v1/learning/conversations/open", headers=headers).json()["state"] == "learning"
