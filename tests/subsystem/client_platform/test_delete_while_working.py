"""Deleting a chat whose work still runs: the work stops first, then the chat is deleted, or nothing is (U194)."""
from __future__ import annotations

import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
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
def impatient(monkeypatch):
    """The wait for work that doesn't stop, without its ten seconds."""
    from row_bot.application import conversation_deletion

    monkeypatch.setattr(conversation_deletion, "STOP_SECONDS", 0.3)


@pytest.fixture
def working(platform, timers):
    """A turn of the chat that said ``words`` and then waits for its model. It ends on Stop, unless it is ``deaf``:
    then only when released, which the returned function does."""
    running: list[tuple] = []

    def start(*words: str, deaf: bool = False):
        barrier = StreamBarrier(release_on_cancel=not deaf)
        fake = ScriptedAgentStream((*(("token", word) for word in words), barrier))
        receipt = submit(platform, fake, "working")
        handle = platform.registry.get(receipt["execution_id"])
        running.append((barrier, handle))
        assert barrier.entered.wait(10)

        def end() -> None:
            barrier.release.set()
            assert handle.producer_done.wait(10)
        end.fake = fake
        return end

    yield start
    for barrier, handle in running:
        barrier.release.set()
        platform.registry.cancel(handle)
        assert handle.producer_done.wait(10)


def _run(service, kind: str, label: str, payload: dict | None = None) -> dict:
    return service.execute(owner_id="fixture-owner", idempotency_key=fixture_id(label + ":key"),
                           command=command(kind, label, payload), target=CHAT)


def _steer(service) -> None:
    _run(service, "conversation.steer", "waiting", {"text": "And one more thing", "steering_id": fixture_id("waiting")})


def _waiting(service) -> list[tuple[str, str]]:
    from row_bot.application.client_queue import read_queue

    return [(item.text, item.state) for item in read_queue(service, CHAT, waiting=True).items]


def _listed(service) -> list[str]:
    return [item["id"] for item in service.list_conversations()["items"]]


def _finish() -> int:
    from row_bot.thread_cleanup import finish_held_deletions

    return finish_held_deletions(now=datetime.now(timezone.utc) + timedelta(seconds=35))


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


def _ordinary(service) -> bool:
    from row_bot.application.conversation_open import read_open
    from row_bot.runtime import admissions

    assert read_open(service, CHAT)
    return CHAT in _listed(service) and admissions.deletion_state(CHAT) == "active"


def _answers(service, label: str) -> bool:
    """The chat takes a message and answers it."""
    another = ScriptedAgentStream((("done", "Again"),))
    receipt = submit(service, another, label)
    assert service.registry.get(receipt["execution_id"]).producer_done.wait(10)
    return len(another.calls) == 1


def test_a_chat_waiting_for_its_model_is_stopped_and_deleted_with_undo(platform, working):
    working()
    assert _run(platform, "conversation.delete", "delete", {"undo": True})["status"] == "DeleteCompleted"
    assert not platform.registry.active(CHAT)
    assert CHAT not in _listed(platform)
    assert _finish() == 1
    assert _gone()


def test_without_undo_it_is_stopped_and_removed_at_once(platform, working):
    working("So far")
    assert _run(platform, "conversation.delete", "delete")["status"] == "DeleteCompleted"
    assert _gone()


def test_work_that_stops_some_time_later_is_waited_for_and_nothing_else_waits_meanwhile(platform, working):
    end = working("So far", deaf=True)
    with ThreadPoolExecutor(1) as pool:
        deleting = pool.submit(_run, platform, "conversation.delete", "delete", {"undo": True})
        for _ in range(200):
            if platform.registry.active(CHAT)[0].status == "stopping":
                break
            time.sleep(0.02)
        # A page that lost its connection hears that it is going on; other chats' commands run.
        assert platform.receipt("fixture-owner", fixture_id("delete:command"))["status"] == "admitting"
        renamed = platform.execute(owner_id="fixture-owner", idempotency_key=fixture_id("rename:key"), target="conversation-b",
                                   command=command("conversation.rename", "rename", {"title": "Another"}))
        assert renamed["status"] == "completed"
        assert not deleting.done() and _ordinary(platform)
        end()
        assert deleting.result(10)["status"] == "DeleteCompleted"
    assert CHAT not in _listed(platform)


def test_undo_brings_back_every_word_and_the_messages_that_waited(platform, working):
    end = working("Half an ", "answer")
    asked = _words()
    _steer(platform)
    _run(platform, "conversation.delete", "delete", {"undo": True})
    assert _run(platform, "conversation.restore", "restore")["status"] == "completed"
    assert _ordinary(platform)
    after = _words()
    assert after[:len(asked)] == asked
    assert after[len(asked)].startswith("Half an answer")
    # What waited is there to send, edit or discard, and nothing of it went by itself.
    assert _waiting(platform) == [("And one more thing", "paused")]
    assert len(end.fake.calls) == 1
    assert _finish() == 0


@pytest.mark.parametrize("payload", [{"undo": True}, {}], ids=["with undo", "without"])
def test_a_chat_whose_work_does_not_stop_stays_an_ordinary_one(platform, working, impatient, timers, payload):
    end = working("So far", deaf=True)
    _steer(platform)
    timers.clear()
    assert _run(platform, "conversation.delete", "delete", payload)["status"] == "DeleteBlocked"
    assert _ordinary(platform)
    assert _waiting(platform) == [("And one more thing", "paused")]
    assert not timers and _finish() == 0
    end()
    assert any(word.startswith("So far") for word in _words())
    # Now it can be deleted.
    assert _run(platform, "conversation.delete", "again", {"undo": True})["status"] == "DeleteCompleted"
    assert _finish() == 1 and _gone()


def test_nothing_starts_in_a_chat_whose_work_is_being_stopped_for_a_delete(platform):
    from row_bot.application.client_platform import ClientPlatformError
    from row_bot.application.conversation_deletion import stopped_first

    with stopped_first(platform, CHAT):
        another = ScriptedAgentStream((("done", "Must never dispatch"),))
        with pytest.raises(ClientPlatformError, match="conversation_deleting"):
            submit(platform, another, "in-the-gap")
        assert not another.calls
        assert _ordinary(platform)
    assert _answers(platform, "after")


def test_a_crash_between_the_stop_and_the_delete_leaves_an_ordinary_chat(platform, working, monkeypatch):
    from row_bot.application import conversation_deletion
    from row_bot.thread_cleanup import resume_held_deletions

    working("So far")
    monkeypatch.setattr(conversation_deletion, "delete_now", lambda *_args, **_more: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        _run(platform, "conversation.delete", "delete", {"undo": True})
    resume_held_deletions()
    assert _ordinary(platform)
    assert any(word.startswith("So far") for word in _words())
    assert _answers(platform, "after-crash")


def test_a_delete_of_a_chat_that_changed_since_stops_nothing(platform, working):
    from row_bot.application.client_platform import ClientPlatformError

    working()
    stale = command("conversation.delete", "stale", {"undo": True}, revision="99")
    with pytest.raises(ClientPlatformError, match="revision_conflict"):
        platform.execute(owner_id="fixture-owner", idempotency_key=fixture_id("stale:key"), command=stale, target=CHAT)
    assert platform.registry.active(CHAT)[0].status != "stopping"


def test_a_chat_deleted_along_with_something_else_is_never_left_in_between(platform, working, timers):
    """As with its workflow or its design, which delete their chats themselves and don't wait."""
    from row_bot import thread_cleanup

    end = working("So far", deaf=True)
    _steer(platform)
    assert thread_cleanup.delete_threads([CHAT]).deleted == 0
    assert _ordinary(platform)
    assert _waiting(platform) == [("And one more thing", "paused")]
    end()
    assert thread_cleanup.delete_threads([CHAT]).deleted == 1
    assert _gone()


@pytest.mark.parametrize("status", ["running", "waiting_approval", "interrupted"])
def test_the_chats_helpers_stop_with_it_and_go_with_it(platform, timers, status):
    from row_bot import agent_runs

    run = agent_runs.create_agent_run(kind="subagent", status=status, parent_thread_id=CHAT,
                                      thread_id="helper-of-a", prompt="Look it up", display_name="Helper")
    assert _run(platform, "conversation.delete", "delete", {"undo": True})["status"] == "DeleteCompleted"
    assert CHAT not in _listed(platform)
    assert agent_runs.get_agent_run(run["id"])["status"] == "stopped"
    assert _finish() == 1 and _gone()
    assert agent_runs.get_agent_run(run["id"]) is None


def test_a_helper_that_does_not_stop_keeps_the_chat(platform, impatient, monkeypatch):
    from row_bot import agent_runner, agent_runs

    run = agent_runs.create_agent_run(kind="subagent", status="running", parent_thread_id=CHAT,
                                      thread_id="helper-of-a", prompt="Look it up", display_name="Helper")
    monkeypatch.setattr(agent_runner, "list_active_agent_run_ids", lambda: [run["id"]])
    assert _run(platform, "conversation.delete", "delete", {"undo": True})["status"] == "DeleteBlocked"
    assert _ordinary(platform)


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
