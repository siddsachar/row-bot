"""Nothing of Google's is kept after Google is disconnected (A1, Google's Workspace AI Tools Addendum).

A memory the agent saves in a chat Google's data came into is Google's, unless the person asked for it in their own
words; disconnecting Google deletes those that have no other source (their knowledge-graph facts and wiki pages
with them), Google's results kept for paging and the activity log's rows of Google's tools, and nothing else.
Google's IDs and metadata are kept 30 days at most. Privacy: these stay in the pull request lane.
"""

from __future__ import annotations

import os
import time

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from row_bot import activity_log
from tests.fixtures.memory_stack import fresh_memory_stack

pytestmark = pytest.mark.subsystem


@pytest.fixture
def chat(tmp_path, monkeypatch, reload_for_data_dir):
    """A memory store, a chat Google's mail came into ("inbox") and a plain one; each save names its chat and turn."""

    stack = fresh_memory_stack(tmp_path, monkeypatch, reload_for_data_dir)
    memory_tool = stack["memory_tool"]
    monkeypatch.setattr(memory_tool, "_check_contradiction", lambda *_args, **_kwargs: None)
    from row_bot import agent, threads

    threads.create_thread("Inbox", thread_id="inbox", seed_default_skills=False)
    threads.create_thread("Plain", thread_id="plain", seed_default_skills=False)
    threads.mark_google_content("inbox")
    where = {"chat": "inbox", "turn": ()}
    monkeypatch.setattr("row_bot.tool_outputs.current_thread_id", lambda: where["chat"])
    monkeypatch.setattr(agent, "current_turn_messages", lambda: where["turn"])

    def save(subject: str, text: str, *, said: str = "What did Amy say?", chat_id: str = "inbox") -> str:
        where["chat"], where["turn"] = chat_id, (HumanMessage(content=said), AIMessage(content="Here it is."))
        saved = memory_tool._save_memory("fact", subject, text)
        return next(line.split(": ", 1)[1] for line in saved.splitlines() if line.startswith("ID: "))

    return stack, save


def _source(memory_id: str) -> str | None:
    from row_bot import knowledge_graph

    entity = knowledge_graph.get_entity(memory_id)
    return entity["source"] if entity else None


def test_disconnecting_google_deletes_only_the_memories_from_googles_data(chat):
    from row_bot import google_content

    _stack, save = chat
    from_mail = save("Amy's flight", "Amy's flight lands at 9.")
    asked = save("Dentist", "The user's dentist is Dr Lee.", said="Remember my dentist is Dr Lee.")
    plain = save("Tea", "The user likes green tea.", said="I like green tea", chat_id="plain")
    assert [_source(item) for item in (from_mail, asked, plain)] == ["google", "live", "live"]

    removed = google_content.forget_google_data()

    assert removed["memories"] == 1
    assert _source(from_mail) is None
    assert _source(asked) == "live" and _source(plain) == "live"


def test_a_person_who_keeps_googles_memories_keeps_them(chat):
    from row_bot import google_content

    _stack, save = chat
    from_mail = save("Amy's flight", "Amy's flight lands at 9.")

    assert google_content.forget_google_data(memories=False)["memories"] == 0
    assert _source(from_mail) == "google"


def test_a_memory_from_google_the_person_states_too_is_theirs_and_stays(chat):
    from row_bot import google_content, knowledge_graph, memory_reconcile

    _stack, save = chat
    from_mail = save("Amy's flight", "Amy's flight lands at 9.")
    target = knowledge_graph.get_entity(from_mail)
    told = memory_reconcile.NewMemory("fact", "Amy's flight", "Amy's flight lands at 9 at terminal 2.", source="live")

    memory_reconcile.apply([("update", told, target, told.content)], actor="manual")
    google_content.forget_google_data()

    assert _source(from_mail) == "live"


def test_memory_reads_no_answer_after_googles_data_came_into_the_chat(chat, monkeypatch):
    from row_bot import memory_extraction, threads

    read = AIMessage(content="", id="a1", tool_calls=[{"id": "g1", "name": "search_gmail", "args": {}}])
    messages = [
        HumanMessage(content="I like green tea.", id="h1"), AIMessage(content="Noted: green tea.", id="a0"),
        HumanMessage(content="What did Amy say?", id="h2"), read,
        ToolMessage(content="Amy: my flight lands at 9.", tool_call_id="g1", name="search_gmail", id="t1"),
        AIMessage(content="Amy's flight lands at 9.", id="a2"),
        HumanMessage(content="Thanks", id="h3"), AIMessage(content="Amy lands at 9, so leave at 8.", id="a3"),
    ]
    monkeypatch.setattr(threads, "get_latest_checkpoint_messages", lambda _thread_id: messages)

    read_back = memory_extraction._get_thread_messages("inbox")

    trusted = [item["content"] for item in read_back if item.get("trusted")]
    assert trusted == ["Noted: green tea."]  # every answer after Google's result is left out
    assert [item["content"] for item in read_back if item["role"] == "user"] == [
        "I like green tea.", "What did Amy say?", "Thanks"]


def _kept_result(tool: str, *, thread_id: str, text: str, age_days: float = 0) -> str:
    from row_bot import tool_outputs

    handle = tool_outputs.spill(text, thread_id=thread_id, source=tool)
    path = tool_outputs.outputs_root() / tool_outputs.thread_folder_name(thread_id) / f"{handle}.txt"
    then = time.time() - age_days * 86_400
    os.utime(path, (then, then))
    return handle


def _logged(tool: str, call_id: str, *, age_days: float = 0) -> None:
    activity_log.record(activity_log.ToolCall(call_id=call_id, tool=tool, thread_id="inbox",
                                              at=time.time() - age_days * 86_400))
    activity_log.flush()


def _tools_logged() -> list[str]:
    return sorted(row["tool"] for row in activity_log.query(limit=50)[0])


def test_disconnecting_google_keeps_none_of_its_results_or_activity(chat):
    from row_bot import google_content, tool_outputs

    mail = _kept_result("get_gmail_message", thread_id="inbox", text="Amy: " + "x" * 200)
    page = _kept_result("web_fetch", thread_id="inbox", text="A web page " + "y" * 200)
    _logged("search_gmail", "c1")
    _logged("web_search", "c2")

    google_content.forget_google_data()

    assert tool_outputs.saved_output_source(mail) is None
    assert tool_outputs.saved_output_source(page) is not None
    assert _tools_logged() == ["web_search"]


def test_googles_ids_and_metadata_are_kept_thirty_days_at_most(chat):
    from row_bot import google_content, tool_outputs

    old = _kept_result("get_gmail_message", thread_id="inbox", text="Old: " + "x" * 200, age_days=31)
    new = _kept_result("get_gmail_message", thread_id="inbox", text="New: " + "z" * 200, age_days=29)
    _logged("search_events", "old", age_days=31)
    _logged("search_events", "new", age_days=29)
    _logged("web_search", "web", age_days=31)

    google_content.keep_within_retention()

    assert tool_outputs.saved_output_source(old) is None and tool_outputs.saved_output_source(new) is not None
    assert _tools_logged() == ["search_events", "web_search"]  # the newer Google row, and the web's own 90 days
