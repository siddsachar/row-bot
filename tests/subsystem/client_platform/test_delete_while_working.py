"""Deleting a chat whose work still runs: gone at once, removed once that work stopped, and Undo loses nothing (U194)."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

from tests.contracts.client_platform.test_headless_lifecycle import command, platform as bare_platform, submit  # noqa: F401
from tests.helpers.client_platform_fakes import ScriptedAgentStream, StreamBarrier, fixture_id

CHAT = "conversation-a"


@pytest.fixture
def platform(bare_platform, monkeypatch):  # noqa: F811
    """With the app's own saver on the chats' own database: it is what refuses the writes of a chat being deleted."""
    from row_bot import threads

    with closing(sqlite3.connect(threads.DB_PATH, check_same_thread=False)) as connection:
        monkeypatch.setattr(threads, "checkpointer", threads._DeletionAwareSqliteSaver(connection))
        yield bare_platform
        bare_platform.registry.shutdown()
        for handle in bare_platform.registry.active():
            assert handle.producer_done.wait(10)
        from row_bot.application.client_platform import settle_background

        assert settle_background(10), "Fixture left background work running"


@pytest.fixture
def timers(monkeypatch):
    from row_bot import thread_cleanup

    started: list[float] = []
    monkeypatch.setattr(thread_cleanup, "_start_purge_timer", started.append)
    return started


@pytest.fixture
def notices(monkeypatch):
    from row_bot import notifications

    shown: list[dict] = []
    monkeypatch.setattr(notifications, "notify",
                        lambda title, message, **more: shown.append({"title": title, "message": message, **more}))
    return shown


@pytest.fixture
def working(platform, timers):
    """A turn of the chat that said ``words`` and then hears nothing, not even Stop, until it is released."""
    running: list[tuple] = []

    def start(*words: str):
        barrier = StreamBarrier()
        fake = ScriptedAgentStream((*(("token", word) for word in words), barrier))
        receipt = submit(platform, fake, "working")
        handle = platform.registry.get(receipt["execution_id"])
        running.append((barrier, handle))
        assert barrier.entered.wait(10)

        def end() -> None:
            barrier.release.set()
            assert handle.producer_done.wait(10)
        return end

    yield start
    for barrier, handle in running:
        barrier.release.set()
        assert handle.producer_done.wait(10)


def _run(service, kind: str, label: str, payload: dict | None = None) -> dict:
    return service.execute(owner_id="fixture-owner", idempotency_key=fixture_id(label + ":key"),
                           command=command(kind, label, payload), target=CHAT)


def _listed(service) -> list[str]:
    return [item["id"] for item in service.list_conversations()["items"]]


def _finish(seconds: float = 35) -> int:
    from row_bot.thread_cleanup import finish_held_deletions

    return finish_held_deletions(now=datetime.now(timezone.utc) + timedelta(seconds=seconds))


def _words() -> list[str]:
    from row_bot import threads

    return [str(message.content) for message in threads.get_latest_checkpoint_messages(CHAT)]


def _gone() -> bool:
    """Removed for good, not only hidden."""
    from row_bot import threads
    from row_bot.runtime import admissions

    with closing(sqlite3.connect(threads.DB_PATH)) as conn:
        row = conn.execute("SELECT 1 FROM thread_meta WHERE thread_id=?", (CHAT,)).fetchone()
    return row is None and _words() == [] and admissions.deletion_receipt(CHAT) == "DeleteCompleted"


def _refuses_new_messages(service) -> None:
    from row_bot.application.client_platform import ClientPlatformError

    another = ScriptedAgentStream((("done", "Must never dispatch"),))
    with pytest.raises(ClientPlatformError, match="conversation_deleting|generation_active"):
        submit(service, another, "after-delete")
    assert not another.calls


@pytest.mark.parametrize("payload", [{"undo": True}, {}], ids=["with undo", "without"])
def test_a_chat_waiting_for_its_model_leaves_the_lists_at_once_and_is_removed_once_it_stopped(
        platform, working, timers, payload):
    end = working()
    assert _run(platform, "conversation.delete", "delete", payload)["status"] == "DeleteCompleted"
    assert CHAT not in _listed(platform)
    _refuses_new_messages(platform)
    # Undo has ended and the model still hasn't answered: nothing is removed under it, and it is tried again soon.
    timers.clear()
    assert _finish() == 0
    assert CHAT not in _listed(platform)
    assert _words() and not _gone()
    assert len(timers) == 1 and timers[0] < 10
    end()
    timers.clear()
    assert _finish() == 1
    assert not timers
    assert _gone()


@pytest.mark.parametrize("when", ["while it stops", "once it stopped"])
def test_undo_brings_back_every_word_and_the_chat_takes_messages_again(platform, working, when):
    end = working("Half an ", "answer")
    asked = _words()
    _run(platform, "conversation.delete", "delete", {"undo": True})
    if when == "once it stopped":
        end()
    assert _run(platform, "conversation.restore", "restore")["status"] == "completed"
    end()
    assert CHAT in _listed(platform)
    after = _words()
    assert after[:len(asked)] == asked
    assert after[len(asked)].startswith("Half an answer")
    assert platform.get_conversation(CHAT)["id"] == CHAT
    # The delete that was undone never finishes later.
    assert _finish() == 0
    another = ScriptedAgentStream((("done", "Again"),))
    receipt = submit(platform, another, "after-undo")
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
    assert another.calls


def test_undo_keeps_the_messages_that_waited_and_sends_none_of_them(platform, working):
    from row_bot.application.client_queue import read_queue

    end = working()
    _run(platform, "conversation.steer", "waiting", {"text": "And one more thing", "steering_id": fixture_id("waiting")})
    assert [item.text for item in read_queue(platform, CHAT, waiting=True).items] == ["And one more thing"]
    _run(platform, "conversation.delete", "delete", {"undo": True})
    end()
    _run(platform, "conversation.restore", "restore")
    [item] = read_queue(platform, CHAT, waiting=True).items
    assert (item.text, item.state, item.editable) == ("And one more thing", "paused", True)


def test_a_chat_that_cannot_stop_comes_back_as_an_ordinary_one_and_says_why(
        platform, working, timers, notices, monkeypatch):
    from row_bot import thread_cleanup
    from row_bot.application.client_queue import read_queue

    monkeypatch.setattr(thread_cleanup, "STOP_TRIES", 3)
    end = working("So far")
    _run(platform, "conversation.steer", "waiting", {"text": "And one more thing", "steering_id": fixture_id("waiting")})
    _run(platform, "conversation.delete", "delete", {"undo": True})
    # However late the first look is, as after the computer slept.
    assert _finish(9000) == _finish(9003) == 0
    assert CHAT not in _listed(platform) and not notices
    timers.clear()
    assert _finish(9006) == 0
    assert [item.state for item in read_queue(platform, CHAT, waiting=True).items] == ["paused"]
    assert CHAT in _listed(platform)
    assert platform.get_conversation(CHAT)["id"] == CHAT
    [notice] = notices
    assert "Identical synthetic input" in notice["message"] and notice["conversation_id"] == CHAT
    assert not timers, "it is no longer being deleted"
    end()
    assert any(word.startswith("So far") for word in _words())
    # It can be deleted again, for good.
    _run(platform, "conversation.delete", "again", {"undo": True})
    assert _finish() == 1 and _gone()


def test_a_chat_deleted_along_with_something_else_is_never_left_in_between(platform, working, timers):
    """As with its workflow or its design, which delete their chats themselves."""
    from row_bot import thread_cleanup

    end = working("So far")
    assert thread_cleanup.delete_threads([CHAT]).deleted == 0
    assert CHAT not in _listed(platform)
    assert len(timers) == 1
    end()
    assert _finish() == 1
    assert _gone()


def test_a_helper_still_working_is_stopped_with_the_chat_and_goes_with_it(platform, timers):
    from row_bot import agent_runs

    run = agent_runs.create_agent_run(kind="subagent", status="running", parent_thread_id=CHAT,
                                      thread_id="helper-of-a", prompt="Look it up", display_name="Helper")
    _run(platform, "conversation.delete", "delete", {"undo": True})
    assert CHAT not in _listed(platform)
    assert agent_runs.get_agent_run(run["id"])["status"] == "stopped"
    assert _finish() == 1 and _gone()
    assert agent_runs.get_agent_run(run["id"]) is None


def test_a_helper_waiting_for_an_approval_does_not_keep_the_chat_from_being_removed(platform, timers):
    from row_bot import agent_runs

    run = agent_runs.create_agent_run(kind="subagent", status="waiting_approval", parent_thread_id=CHAT,
                                      thread_id="helper-of-a", prompt="Look it up", display_name="Helper")
    _run(platform, "conversation.delete", "delete", {"undo": True})
    timers.clear()
    if not _finish():
        assert len(timers) == 1, "it is tried again by itself"
        assert _finish() == 1
    assert _gone()
    assert agent_runs.get_agent_run(run["id"]) is None


@pytest.mark.parametrize("phase", ["admission_closed", "stop_requested"])
def test_a_start_makes_a_chat_an_earlier_version_left_half_deleted_ordinary_again(platform, timers, phase):
    from langchain_core.messages import HumanMessage

    from row_bot import threads
    from row_bot.runtime import admissions
    from row_bot.thread_cleanup import resume_held_deletions

    threads.append_checkpoint_messages(CHAT, [HumanMessage(content="Still here", id="kept")])
    admissions.close_admission(CHAT)
    admissions.advance_deletion(CHAT, phase)
    # One deleted with Undo on offer as Row-Bot stopped is finished, not brought back.
    with closing(sqlite3.connect(threads.DB_PATH)) as conn, conn:
        conn.execute("UPDATE thread_meta SET deleted_at=? WHERE thread_id='conversation-b'",
                     (datetime.now(timezone.utc).isoformat(),))
    admissions.close_admission("conversation-b")

    resume_held_deletions()
    assert admissions.deletion_state(CHAT) == "active"
    assert _listed(platform) == [CHAT]
    assert _words() == ["Still here"]
    receipt = submit(platform, ScriptedAgentStream((("done", "Hello"),)), "after-start")
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
    assert _finish() == 1
    assert _listed(platform) == [CHAT]


def test_a_start_finishes_a_removal_that_had_begun(platform, timers):
    from row_bot.runtime import admissions
    from row_bot.thread_cleanup import resume_held_deletions

    admissions.close_admission(CHAT)
    admissions.advance_deletion(CHAT, "children_cleaned")
    resume_held_deletions()
    assert CHAT not in _listed(platform)
    assert timers
    assert _finish() == 1 and _gone()
