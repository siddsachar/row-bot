"""A message whose request failed: sent or not sent is found out, and it is never sent twice."""
from __future__ import annotations

from contextlib import closing, contextmanager
import sqlite3
import threading

from langchain_core.messages import AIMessage
import pytest

from tests.contracts.client_platform.test_headless_lifecycle import command, platform as platform, submit
from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream, StreamBarrier, fixture_id
from row_bot.application import client_platform, client_queue
from row_bot.application.client_platform import ClientPlatformError
from row_bot.runtime import admissions

pytestmark = pytest.mark.subsystem

TEXT = "Identical synthetic input"
NOT_SENT = "message_not_sent"


def reply(label, *before):
    native = fixture_id(label + ":assistant")
    return (*before, CheckpointCommit((AIMessage(content=label, id=native),), native), ("done", label))


def sent_texts():
    from row_bot.threads import get_latest_checkpoint_messages
    return [message.content for message in get_latest_checkpoint_messages("conversation-a") if message.type == "human"]


def check(service, label):
    receipt = service.receipt("fixture-owner", fixture_id(label + ":command"))
    if receipt["status"] != "admitting":
        assert receipt["conversation_id"] == "conversation-a", "a page takes the answer only for its own chat"
    return receipt


def steer(service, label, text="Waiting synthetic input"):
    return service.execute(owner_id="fixture-owner", idempotency_key=fixture_id(label + ":key"), target="conversation-a",
                           command=command("conversation.steer", label, {"steering_id": fixture_id(label), "text": text}))


def finish(service, receipt):
    handle = service.registry.get(receipt["execution_id"])
    assert handle.producer_done.wait(10)
    with client_platform._COMMAND_LOCK:
        return handle.status


@contextmanager
def chats_locked(tmp_path):
    """Another program writes the saved chats and doesn't let go: reading them still works."""
    from row_bot import threads
    threads.checkpointer.setup()
    threads.checkpointer.conn.execute("PRAGMA busy_timeout=0")
    with closing(sqlite3.connect(tmp_path / "checkpoint.db", isolation_level=None)) as other:
        other.execute("BEGIN IMMEDIATE")
        yield
        other.execute("ROLLBACK")


@contextmanager
def chats_unreadable(monkeypatch):
    from row_bot import threads

    def unreadable(*_args, **_kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    with monkeypatch.context() as patch:
        patch.setattr(threads.checkpointer, "get_tuple", unreadable)
        yield


@pytest.fixture
def unconfirmed(platform, tmp_path, monkeypatch):
    """A message whose request failed while its chat could be neither written nor read."""
    fake = ScriptedAgentStream(reply("after"))
    with (chats_locked(tmp_path), chats_unreadable(monkeypatch),
          pytest.raises(ClientPlatformError, match="checkpoint_unavailable")):
        submit(platform, fake, "stuck")
    return fake


def test_a_message_the_busy_chat_never_took_says_so_and_sends_once_after(platform, tmp_path):
    fake = ScriptedAgentStream(reply("after"))
    with chats_locked(tmp_path), pytest.raises(ClientPlatformError, match=NOT_SENT):
        submit(platform, fake, "busy")
    receipt = check(platform, "busy")
    assert (receipt["status"], receipt["code"]) == ("rejected", NOT_SENT)
    assert not fake.calls and sent_texts() == []
    assert finish(platform, submit(platform, fake, "again")) == "completed"
    assert sent_texts() == [TEXT] and len(fake.calls) == 1


def test_a_check_settles_it_once_the_chat_can_be_read(platform, unconfirmed, monkeypatch):
    with chats_unreadable(monkeypatch):
        receipt = check(platform, "stuck")
    assert receipt["status"] == "admitting" and not any(key.startswith("_") for key in receipt)
    assert check(platform, "stuck")["code"] == NOT_SENT
    assert finish(platform, submit(platform, unconfirmed, "again")) == "completed"
    assert sent_texts() == [TEXT] and len(unconfirmed.calls) == 1


def test_a_saved_message_whose_request_failed_is_not_offered_again(platform, monkeypatch):
    fake = ScriptedAgentStream(reply("later"))
    with monkeypatch.context() as patch:
        def fails(*_args):
            raise sqlite3.OperationalError("database is locked")
        patch.setattr(admissions, "admit", fails)
        result = submit(platform, fake, "saved")
    assert (result["status"], result["submission_id"]) == ("accepted", fixture_id("saved"))
    assert check(platform, "saved")["status"] == "accepted"
    assert submit(platform, fake, "saved") == result, "the same request again is answered, not run"
    assert sent_texts() == [TEXT] and not fake.calls


def test_a_turn_that_started_stays_the_sent_message(platform, monkeypatch):
    barrier = StreamBarrier()
    fake = ScriptedAgentStream(reply("running", barrier))
    with monkeypatch.context() as patch:
        def fails(*_args):
            raise sqlite3.OperationalError("database is locked")
        patch.setattr(admissions, "complete_command", fails)
        result = submit(platform, fake, "running")
    try:
        assert barrier.entered.wait(10)
        assert result["status"] == "accepted" and check(platform, "running")["status"] == "accepted"
    finally:
        barrier.release.set()
    handle = platform.registry.active("conversation-a")
    assert not handle or handle[0].producer_done.wait(10)
    with client_platform._COMMAND_LOCK:
        assert sent_texts() == [TEXT] and len(fake.calls) == 1


def test_a_check_leaves_a_slow_send_alone(platform, monkeypatch):
    from row_bot import threads
    saving, go_on = threading.Event(), threading.Event()
    append = threads.append_checkpoint_messages

    def slow(*args, **kwargs):
        saving.set()
        assert go_on.wait(10)
        return append(*args, **kwargs)

    monkeypatch.setattr(threads, "append_checkpoint_messages", slow)
    fake = ScriptedAgentStream(reply("slow"))
    results = []
    sender = threading.Thread(target=lambda: results.append(submit(platform, fake, "slow")))
    sender.start()
    try:
        assert saving.wait(10)
        assert check(platform, "slow")["status"] == "admitting"
    finally:
        go_on.set()
        sender.join(10)
    assert finish(platform, results[0]) == "completed"
    assert check(platform, "slow")["status"] == "accepted" and sent_texts() == [TEXT]


def test_starting_row_bot_settles_what_an_earlier_run_left(platform, unconfirmed, monkeypatch):
    with chats_unreadable(monkeypatch):
        admissions.recover("next-run")
    with admissions.transaction() as conn:
        assert conn.execute("SELECT status FROM client_commands").fetchone()[0] == "admitting"
    admissions.recover("next-run")
    with admissions.transaction() as conn:
        assert conn.execute("SELECT status FROM client_commands").fetchone()[0] == "rejected"
    assert check(platform, "stuck")["code"] == NOT_SENT
    assert finish(platform, submit(platform, unconfirmed, "again")) == "completed"
    assert sent_texts() == [TEXT]


def test_a_message_that_failed_before_anything_was_kept_is_settled_at_start_too(platform, monkeypatch):
    from row_bot import threads
    fake = ScriptedAgentStream(reply("after"))

    def busy(*_args):
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as patch, chats_unreadable(monkeypatch), pytest.raises(sqlite3.OperationalError):
        patch.setattr(threads, "migrate_checkpoint_message_ids", busy)
        submit(platform, fake, "early")
    admissions.recover("next-run")
    assert check(platform, "early")["code"] == NOT_SENT


def test_a_waiting_message_the_busy_chat_never_took_waits_once_after(platform, tmp_path):
    barrier = StreamBarrier()
    fake = ScriptedAgentStream(reply("first", barrier))
    receipt = submit(platform, fake, "first")
    assert barrier.entered.wait(10)
    try:
        with chats_locked(tmp_path), pytest.raises(ClientPlatformError, match=NOT_SENT):
            steer(platform, "waits")
        assert check(platform, "waits")["code"] == NOT_SENT
        steer(platform, "waits-again")
        waiting = client_queue.read_queue(platform, "conversation-a", waiting=True)
        assert [item.id for item in waiting.items] == [fixture_id("waits-again")]
    finally:
        platform.registry.get(receipt["execution_id"]).cancel_scope.cancel()
        barrier.release.set()
        assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)


def test_a_half_kept_waiting_message_is_withdrawn_before_it_is_offered_again(platform, monkeypatch):
    """Its text was staged, then the waiting list itself couldn't be written: it must never go out beside its copy."""
    barrier = StreamBarrier()
    receipt = submit(platform, ScriptedAgentStream(reply("first", barrier)), "first")
    assert barrier.entered.wait(10)
    try:
        with monkeypatch.context() as patch:
            save, transaction = client_queue._save, admissions.transaction

            def then_busy(*args):
                revision = save(*args)

                def busy():
                    raise sqlite3.OperationalError("database is locked")
                patch.setattr(admissions, "transaction", busy)
                return revision

            patch.setattr(client_queue, "_save", then_busy)
            with pytest.raises(sqlite3.OperationalError):
                steer(platform, "half")
            assert admissions.transaction is not transaction
        assert check(platform, "half")["code"] == NOT_SENT
        steer(platform, "half-again")
        waiting = client_queue.read_queue(platform, "conversation-a", waiting=True)
        assert [item.id for item in waiting.items] == [fixture_id("half-again")]
    finally:
        platform.registry.get(receipt["execution_id"]).cancel_scope.cancel()
        barrier.release.set()
        assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)


def test_a_message_the_helpers_chat_already_took_is_not_offered_again(platform, monkeypatch):
    """With agents at work, a message goes to the turn that waits for them, not to the waiting list."""
    from row_bot import agent_orchestrator as orchestrator
    made = orchestrator.create_or_get_orchestration(
        parent_thread_id="conversation-a", parent_generation_id="parent-turn", root_objective="Synthetic",
        model_ref="fixture/model", approval_mode="block", runtime_surface="normal_chat", orchestration_version=2)
    with admissions.transaction() as conn:
        conn.execute("UPDATE agent_orchestrations SET status='waiting_children',parent_state='waiting' WHERE id=?",
                     (made["id"],))

    def wakes_nobody(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(orchestrator, "request_parent_wake", wakes_nobody)
    assert steer(platform, "routed")["status"] == "accepted"
    assert orchestrator.parent_steering_recorded("conversation-a", fixture_id("routed"))
    assert check(platform, "routed")["status"] == "accepted"


def test_a_resume_that_never_started_can_be_pressed_again(platform, monkeypatch):
    from row_bot import threads
    fake = ScriptedAgentStream(reply("first"), reply("resumed"))
    assert finish(platform, submit(platform, fake, "first")) == "completed"

    def busy(*_args):
        raise sqlite3.OperationalError("database is locked")

    def resume(label):
        return platform.execute(owner_id="fixture-owner", idempotency_key=fixture_id(label + ":key"),
                                target="conversation-a", command=command("conversation.resume", label, {
                                    "model_selection": {"provider_id": "fixture", "model_ref": "fixture/model"}}))

    with monkeypatch.context() as patch, pytest.raises(ClientPlatformError, match=NOT_SENT):
        patch.setattr(threads, "migrate_checkpoint_message_ids", busy)
        resume("resume")
    assert check(platform, "resume")["code"] == NOT_SENT
    assert finish(platform, resume("resume-again")) == "completed"
    assert sent_texts() == [TEXT] and len(fake.calls) == 2


def test_a_refusal_read_back_by_a_check_names_its_chat(platform):
    barrier = StreamBarrier()
    receipt = submit(platform, ScriptedAgentStream(reply("first", barrier)), "first")
    try:
        with pytest.raises(ClientPlatformError, match="generation_active"):
            submit(platform, ScriptedAgentStream(), "second")
        assert check(platform, "second")["code"] == "generation_active"
    finally:
        barrier.release.set()
        assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
