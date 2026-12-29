"""Ordinary queued inputs use real checkpoint/admission owners and fake effects."""
from __future__ import annotations

from contextlib import closing

from dataclasses import asdict
import json
import sqlite3
import threading

from langchain_core.messages import AIMessage
import pytest

from tests.contracts.client_platform.test_headless_lifecycle import platform, command, submit
from tests.contracts.client_platform.test_protocol_boundaries import client as client, protocol_clock as protocol_clock
from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream, StreamBarrier, fixture_id
from row_bot.application import client_queue
from row_bot.runtime import admissions

pytestmark = pytest.mark.subsystem


def execute(service, kind, label, payload):
    return service.execute(owner_id="fixture-owner", idempotency_key=fixture_id(label + ":key"),
                           target="conversation-a", command=command(kind, label, payload))


def enqueue(service, label, text="Same A"):
    return execute(service, "conversation.steer", label,
                   {"steering_id": fixture_id(label), "text": text})


def completed(label, *before):
    native_id = fixture_id(label + ":assistant")
    return (*before, CheckpointCommit((AIMessage(content=label, id=native_id),), native_id), ("done", label))


def settle(service):
    # Finalization owns this lock through the next admission; this observes the
    # complete handoff, rather than assuming producer_done implies a drain.
    from row_bot.application.client_platform import _COMMAND_LOCK
    with _COMMAND_LOCK:
        return client_queue.read_queue(service, "conversation-a")


@pytest.mark.slow
def test_seven_exact_inputs_drain_in_order_without_entering_current_prompt(platform, monkeypatch):
    from row_bot import threads
    barriers = [StreamBarrier() for _ in range(8)]
    fake = ScriptedAgentStream(*(completed(str(i), barrier) for i, barrier in enumerate(barriers)))
    receipt = submit(platform, fake, "initial-seven")
    assert barriers[0].entered.wait(10)
    try:
        receipts = [enqueue(platform, f"queued-{i}", ["Same A", "B", "Same A"][i % 3]) for i in range(7)]
        ids = [item["submission_id"] for item in receipts]
        assert set(ids).isdisjoint(message.id for message in threads.get_latest_checkpoint_messages("conversation-a"))
        _, staged = client_queue._staged("conversation-a")
        assert [message.id for message in staged["messages"]] == ids
        with admissions.transaction() as conn:
            records = [dict(row) for row in conn.execute("SELECT * FROM generation_passes WHERE queue_state!=''")]
        assert "Same A" not in json.dumps(records) and "text" not in records[0]
        view = settle(platform)
        assert [item.id for item in view.items] == ids
        assert all(item.state == "queued" and item.editable for item in view.items)
        for i in range(7):
            barriers[i].release.set()
            assert barriers[i + 1].entered.wait(10)
            view = settle(platform)
            assert [item.state for item in view.items] == ["consumed"] * i + ["dispatching"] + ["queued"] * (6 - i)
        final = platform.registry.active("conversation-a")[0]
        barriers[-1].release.set()
        assert final.producer_done.wait(10)
        view = settle(platform)
        assert all(item.state == "consumed" and not item.editable for item in view.items)
        assert [call["submission_id"] for call in fake.calls[1:]] == ids
        assert [item.text for item in view.items] == [["Same A", "B", "Same A"][i % 3] for i in range(7)]
        assert client_queue._staged("conversation-a")[1]["messages"] == []
        assert fake.external_call_count == 0
    finally:
        platform.registry.stop("conversation-a")
        for barrier in barriers:
            barrier.release.set()


def test_edit_remove_exact_revision_and_response_loss(platform):
    from row_bot.application.client_platform import ClientPlatformError
    barrier = StreamBarrier()
    receipt = submit(platform, ScriptedAgentStream((barrier,)), "edit-initial")
    assert barrier.entered.wait(10)
    try:
        first = enqueue(platform, "edit-one")
        assert enqueue(platform, "edit-one") == first
        second = enqueue(platform, "remove-two")
        edited = execute(platform, "conversation.queue.edit", "edit-command", {
            "submission_id": first["submission_id"], "expected_queue_revision": "0", "text": "Changed A"})
        assert edited["revision"] == "1"
        with pytest.raises(ClientPlatformError, match="queue_revision_conflict"):
            execute(platform, "conversation.queue.remove", "stale-edit", {
                "submission_id": first["submission_id"], "expected_queue_revision": "0"})
        execute(platform, "conversation.queue.remove", "remove-command", {
            "submission_id": second["submission_id"], "expected_queue_revision": "0"})
        view = settle(platform)
        assert [(item.text, item.state) for item in view.items] == [("Changed A", "queued"), ("", "cancelled")]
        assert [message.id for message in client_queue._staged("conversation-a")[1]["messages"]] == [first["submission_id"]]
    finally:
        platform.registry.stop("conversation-a")
        barrier.release.set()
        assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)


def test_stop_pauses_unconsumed_and_explicit_dispatch_uses_frozen_controls(platform):
    from row_bot import threads
    barrier, next_barrier = StreamBarrier(), StreamBarrier()
    fake = ScriptedAgentStream((barrier,), completed("explicit-next", next_barrier))
    captured = []
    original = fake.stream
    def stream(text, enabled, config, **kwargs):
        captured.append((text, dict(config["configurable"])))
        yield from original(text, enabled, config, **kwargs)
    receipt = submit(platform, fake, "stop-initial")
    platform.stream_factory = stream
    assert barrier.entered.wait(10)
    queued = enqueue(platform, "stop-pending", "Frozen input")
    execute(platform, "conversation.stop", "stop-command", {})
    barrier.release.set()
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
    view = settle(platform)
    assert view.items[0].state == "paused" and len(fake.calls) == 1
    _, staged = client_queue._staged("conversation-a")
    frozen = staged["messages"][0].additional_kwargs["client_queue"]["context"]["configurable"]
    with closing(sqlite3.connect(threads.DB_PATH)) as conn, conn:
        conn.execute("UPDATE thread_meta SET client_runtime_mode='chat_only',agent_profile_id='changed-panel' WHERE thread_id='conversation-a'")
    result = execute(platform, "conversation.queue.dispatch", "explicit-dispatch", {
        "submission_id": queued["submission_id"], "expected_queue_revision": view.items[0].revision})
    try:
        assert next_barrier.entered.wait(10)
        assert captured[-1][0] == "Frozen input"
        assert all(captured[-1][1][key] == frozen[key] for key in ("model_override", "approval_mode", "agent_profile_id", "runtime_mode"))
    finally:
        next_barrier.release.set()
        assert platform.registry.get(result["execution_id"]).producer_done.wait(10)
    assert settle(platform).items[0].state == "consumed"


def test_stop_with_a_waiting_message_stays_sendable_and_never_wedges(platform):
    """B107: after Stop, the waiting message is listed, refuses nothing silently
    and can be sent or discarded; a refused send ran nothing."""
    from row_bot.application.client_platform import ClientPlatformError
    barrier, sent_barrier = StreamBarrier(), StreamBarrier()
    fake = ScriptedAgentStream((barrier,), completed("sent-now", sent_barrier), completed("after-discard"))
    receipt = submit(platform, fake, "wedge-initial")
    assert barrier.entered.wait(10)
    queued = enqueue(platform, "wedge-waiting", "Waiting follow-up")
    execute(platform, "conversation.stop", "wedge-stop", {})
    barrier.release.set()
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)

    from row_bot.application.client_platform import _COMMAND_LOCK
    with _COMMAND_LOCK:
        waiting = client_queue.read_queue(platform, "conversation-a", waiting=True, limit=256)
    assert [(item.text, item.state, item.editable) for item in waiting.items] == [
        ("Waiting follow-up", "paused", True)]
    assert not waiting.has_more

    # "Send again" for the stopped message is refused before anything runs:
    # the command is recorded as rejected, so a check reads the refusal back.
    again = command("conversation.submit", "wedge-send-again", {
        "submission_id": fixture_id("wedge-send-again"), "text": "Identical synthetic input",
        "attachment_refs": [], "model_selection": {"provider_id": "fixture", "model_ref": "fixture/model"}})
    with pytest.raises(ClientPlatformError, match="queue_pending"):
        platform.execute(owner_id="fixture-owner", idempotency_key=fixture_id("wedge-send-again:key"),
                         target="conversation-a", command=again)
    assert platform.receipt("fixture-owner", again["command_id"])["status"] == "rejected"
    assert len(fake.calls) == 1

    # Send now: the waiting message runs with its own text.
    result = execute(platform, "conversation.queue.dispatch", "wedge-send-now", {
        "submission_id": queued["submission_id"], "expected_queue_revision": waiting.items[0].revision})
    try:
        assert sent_barrier.entered.wait(10)
        assert fake.calls[-1]["submission_id"] == queued["submission_id"]
    finally:
        sent_barrier.release.set()
        assert platform.registry.get(result["execution_id"]).producer_done.wait(10)
    with _COMMAND_LOCK:
        assert client_queue.read_queue(platform, "conversation-a", waiting=True).items == ()
        # The full history still pages through consumed inputs.
        assert [item.state for item in client_queue.read_queue(platform, "conversation-a").items] == ["consumed"]


def test_waiting_inputs_are_paused_before_the_terminal_state_is_announced(platform, monkeypatch):
    """A client re-reads its waiting messages on the terminal state; it must
    see the paused revision, or its next Send now or Discard conflicts."""
    # An interrupted run pauses its waiting inputs only as it finishes (an
    # explicit Stop pauses them at once).
    barrier = StreamBarrier()
    receipt = submit(platform, ScriptedAgentStream((barrier, ("error", "synthetic failure"))), "order-initial")
    assert barrier.entered.wait(10)
    queued = enqueue(platform, "order-waiting", "Waiting follow-up")
    seen = []
    original = platform.projection.publish

    def publish(conversation_id, kind, payload, *args, **kwargs):
        if kind == "generation.state" and payload.get("quiesced"):
            seen.append(client_queue._row(conversation_id, queued["submission_id"])["queue_state"])
        return original(conversation_id, kind, payload, *args, **kwargs)

    monkeypatch.setattr(platform.projection, "publish", publish)
    barrier.release.set()
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
    assert seen and seen[-1] == "paused"


def test_discarding_the_waiting_message_unblocks_new_messages(platform):
    from row_bot.application.client_platform import ClientPlatformError
    barrier = StreamBarrier()
    fake = ScriptedAgentStream((barrier,), completed("fresh"))
    receipt = submit(platform, fake, "discard-initial")
    assert barrier.entered.wait(10)
    queued = enqueue(platform, "discard-waiting", "Waiting follow-up")
    execute(platform, "conversation.stop", "discard-stop", {})
    barrier.release.set()
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
    with pytest.raises(ClientPlatformError, match="queue_pending"):
        submit(platform, fake, "discard-blocked")
    waiting = settle(platform).items[0]
    execute(platform, "conversation.queue.remove", "discard-remove", {
        "submission_id": queued["submission_id"], "expected_queue_revision": waiting.revision})
    from row_bot.application.client_platform import _COMMAND_LOCK
    with _COMMAND_LOCK:
        assert client_queue.read_queue(platform, "conversation-a", waiting=True).items == ()
    fresh = submit(platform, fake, "discard-fresh")
    assert platform.registry.get(fresh["execution_id"]).producer_done.wait(10)
    assert [call["submission_id"] for call in fake.calls] == [fixture_id("discard-initial"), fixture_id("discard-fresh")]


def test_done_without_effect_proof_never_consumes(platform):
    initial, queued_barrier = StreamBarrier(), StreamBarrier()
    fake = ScriptedAgentStream(completed("first", initial), (queued_barrier, ("done", "No provider output")))
    receipt = submit(platform, fake, "done-initial")
    assert initial.entered.wait(10)
    enqueue(platform, "done-only")
    initial.release.set()
    assert queued_barrier.entered.wait(10)
    handle = platform.registry.active("conversation-a")[0]
    queued_barrier.release.set()
    assert handle.producer_done.wait(10)
    item = settle(platform).items[0]
    assert item.state == "paused" and not item.editable
    assert client_queue._staged("conversation-a")[1]["messages"][0].id == item.id


def test_restart_retains_text_pauses_and_does_not_replay(platform):
    barrier = StreamBarrier()
    fake = ScriptedAgentStream((barrier,))
    receipt = submit(platform, fake, "restart-initial")
    assert barrier.entered.wait(10)
    queued = enqueue(platform, "restart-queued", "Survive restart")
    # Simulate loss after accepted input staging, before any provider boundary.
    platform.registry.stop("conversation-a")
    barrier.release.set()
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
    settle(platform)
    with admissions.transaction() as conn:
        conn.execute("UPDATE generation_passes SET queue_state='queued',queue_epoch='old-process' WHERE submission_id=?", (queued["submission_id"],))
    client_queue.recover_queue(platform.server_epoch)
    view = settle(platform)
    assert [(item.id, item.text, item.state) for item in view.items] == [(queued["submission_id"], "Survive restart", "paused")]
    assert client_queue.dispatch(platform, "conversation-a", automatic=True) is None
    assert len(fake.calls) == 1


def test_unicode_pages_bound_wire_bytes_and_preserve_all_ids(platform):
    barrier = StreamBarrier()
    receipt = submit(platform, ScriptedAgentStream((barrier,)), "pages-initial")
    assert barrier.entered.wait(10)
    try:
        ids = [enqueue(platform, f"page-{i}", "😀" * 16000)["submission_id"] for i in range(5)]
        seen, cursor = [], None
        while True:
            view = client_queue.read_queue(platform, "conversation-a", cursor=cursor)
            assert len(json.dumps(asdict(view)).encode()) <= 256 * 1024
            seen.extend(item.id for item in view.items)
            if not view.has_more:
                break
            assert view.next_cursor != cursor
            cursor = view.next_cursor
        assert seen == ids
        with pytest.raises(admissions.AdmissionError, match="invalid_queue_cursor"):
            client_queue.read_queue(platform, "conversation-b", cursor=cursor)
    finally:
        platform.registry.stop("conversation-a")
        barrier.release.set()
        assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)


def test_preparation_failure_has_no_receipt_and_prepared_ids_ack_exactly(platform, monkeypatch):
    from types import SimpleNamespace
    from row_bot import agent
    from row_bot.runtime import executions
    from langchain_core.messages import HumanMessage
    barrier = StreamBarrier()
    receipt = submit(platform, ScriptedAgentStream((barrier,)), "hook-initial")
    assert barrier.entered.wait(10)
    one = enqueue(platform, "hook-one")
    two = enqueue(platform, "hook-two")
    handle = platform.registry.get(receipt["execution_id"])
    try:
        # Model hook receives only current prepared input identities. A future
        # staged input and an unrelated invocation never gain a consumed ack.
        with admissions.transaction() as conn:
            conn.execute("UPDATE generation_passes SET state='interrupted',queue_state='paused' WHERE submission_id=?", (one["submission_id"],))
        monkeypatch.setattr(executions, "current_execution", lambda: handle)
        monkeypatch.setattr(agent, "_collect_agent_preparation_inputs", lambda *a, **k: SimpleNamespace(execution_budget=None))
        monkeypatch.setattr(agent, "_prepare_with_compaction", lambda value: (_ for _ in ()).throw(RuntimeError("preparation rejected")))
        with pytest.raises(RuntimeError, match="preparation rejected"):
            agent._pre_model_trim({"messages": []})
        # A preparation that fails takes nothing: what the person sent meanwhile still waits.
        assert [item.state for item in settle(platform).items] == ["paused", "queued"]
        prepared = [HumanMessage(content="Same A", id=one["submission_id"])]
        monkeypatch.setattr(agent, "_prepare_with_compaction", lambda value: SimpleNamespace(messages=prepared))
        update = agent._pre_model_trim({"messages": []})
        # The running turn reads what was sent while it works (5.3.1), as the person's own words, once.
        assert [item.state for item in settle(platform).items] == ["consumed", "steered"]
        assert [(m.type, m.id, m.additional_kwargs) for m in update["messages"]] == [
            ("human", two["submission_id"], {"mid_turn": True})], "marked as arrived mid-turn, for Learning"
        assert client_queue._staged("conversation-a")[1]["messages"] == []
        assert "messages" not in agent._pre_model_trim({"messages": []}), "taken once"
        assert client_queue.read_queue(platform, "conversation-a", waiting=True).items == (), "read: it waits no more"
    finally:
        platform.registry.stop("conversation-a")
        barrier.release.set()
        assert handle.producer_done.wait(10)
    shown = [row["message_id"] for row in platform.snapshot("conversation-a")["rows"] if row["role"] == "user"]
    assert shown[-1] == two["submission_id"], "its turn ended before the step was saved: the chat keeps it"


@pytest.mark.parametrize("preparation_fails", [False, True])
def test_chat_only_actual_prepared_boundary_preserves_native_identity(platform, monkeypatch, preparation_fails):
    from row_bot import agent, threads
    from row_bot.providers import readiness
    from row_bot.runtime import executions
    from langchain_core.messages import HumanMessage, AIMessageChunk
    from tests.subsystem.providers.test_chat_only_runtime import _chat_ready_result
    barrier = StreamBarrier()
    receipt = submit(platform, ScriptedAgentStream((barrier,)), "chat-hook-initial")
    assert barrier.entered.wait(10)
    queued = enqueue(platform, "chat-hook-input", "Native queued input")
    future = enqueue(platform, "chat-hook-future", "Future input")
    handle = platform.registry.get(receipt["execution_id"])
    calls = []
    class Model:
        def stream(self, messages, config=None):  # a chat model's own signature
            calls.append(messages)
            assert queued["submission_id"] in [message.id for message in messages]
            assert future["submission_id"] not in [message.id for message in messages]
            assert client_queue._row("conversation-a", queued["submission_id"])["queue_state"] == "consumed"
            yield AIMessageChunk(content="Fake model output")
    try:
        threads.append_checkpoint_messages("conversation-a", [HumanMessage(content="Native queued input", id=queued["submission_id"])])
        with admissions.transaction() as conn:
            conn.execute("UPDATE generation_passes SET state='interrupted',queue_state='paused' WHERE submission_id=?", (queued["submission_id"],))
        monkeypatch.setattr(executions, "current_execution", lambda: handle)
        monkeypatch.setattr(readiness, "evaluate_chat_readiness", lambda _: _chat_ready_result())
        monkeypatch.setattr(agent, "_chat_only_llm", lambda _: Model())
        if preparation_fails:
            monkeypatch.setattr(agent, "_prepare_with_compaction", lambda _: (_ for _ in ()).throw(agent.ContextCompactionError("Synthetic preparation failure")))
        events = list(agent.stream_chat_only("", {"configurable": {
            "thread_id": "conversation-a", "model_override": "model:custom_openai_lab:local-chat",
            "platform_submission_id": queued["submission_id"], "generation_id": handle.generation_id}}))
        assert len(calls) == (0 if preparation_fails else 1)
        assert any(kind == ("error" if preparation_fails else "done") for kind, _ in events)
        assert client_queue._row("conversation-a", queued["submission_id"])["queue_state"] == ("paused" if preparation_fails else "consumed")
        assert client_queue._row("conversation-a", future["submission_id"])["queue_state"] == "queued"
    finally:
        platform.registry.stop("conversation-a")
        barrier.release.set()
        assert handle.producer_done.wait(10)


def test_dispatch_and_edit_race_has_one_exact_revision_winner(platform):
    from concurrent.futures import ThreadPoolExecutor
    from row_bot.application.client_platform import ClientPlatformError
    initial, next_barrier = StreamBarrier(), StreamBarrier()
    fake = ScriptedAgentStream((initial,), completed("race-next", next_barrier))
    receipt = submit(platform, fake, "race-initial")
    assert initial.entered.wait(10)
    queued = enqueue(platform, "race-input")
    platform.registry.stop("conversation-a")
    initial.release.set()
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
    item = settle(platform).items[0]
    race = threading.Barrier(2)
    def mutate(kind):
        race.wait(timeout=10)
        try:
            return execute(platform, "conversation.queue." + kind, "race-" + kind, {
                "submission_id": queued["submission_id"], "expected_queue_revision": item.revision,
                **({"text": "Racing edit"} if kind == "edit" else {})})
        except ClientPlatformError as exc:
            return exc.code
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(mutate, ["edit", "dispatch"]))
        assert sum(isinstance(result, dict) for result in results) == 1
        assert "queue_revision_conflict" in results
        assert len(fake.calls) <= 2
    finally:
        platform.registry.stop("conversation-a")
        next_barrier.release.set()
        for handle in platform.registry.active("conversation-a"):
            assert handle.producer_done.wait(10)


def test_restart_reconciles_staging_commit_and_edit_revision_without_reexecution(platform):
    barrier = StreamBarrier()
    receipt = submit(platform, ScriptedAgentStream((barrier,)), "crash-initial")
    assert barrier.entered.wait(10)
    accepted = enqueue(platform, "crash-accepted", "Retained after commit")
    removed = enqueue(platform, "crash-removed", "Removed input")
    platform.registry.stop("conversation-a")
    barrier.release.set()
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
    settle(platform)
    from row_bot import threads
    with threads.checkpoint_mutation("conversation-a"):
        saved, values = client_queue._staged("conversation-a")
        message = values["messages"][0]
        message.additional_kwargs["client_queue"]["revision"] = 8
        message.content = "Retained edited text"
        values["messages"] = [message]
        client_queue._save("conversation-a", saved, values)
    with admissions.transaction() as conn:
        conn.execute("UPDATE generation_passes SET state='queue_preparing',queue_state='preparing',queue_epoch='lost-process' WHERE submission_id=?", (accepted["submission_id"],))
        conn.execute("UPDATE generation_passes SET state='queued',queue_state='queued',queue_epoch='lost-process' WHERE submission_id=?", (removed["submission_id"],))
    client_queue.recover_queue(platform.server_epoch)
    view = settle(platform)
    assert [(item.text, item.state) for item in view.items] == [("Retained edited text", "paused"), ("", "cancelled")]
    assert view.items[0].revision == "9"
    client_queue.recover_queue(platform.server_epoch)
    assert settle(platform) == view


def test_explicit_resume_can_reach_admitted_input_without_sending_future_queue(platform):
    from row_bot import threads
    from row_bot.application.client_platform import ClientPlatformError
    from langchain_core.messages import HumanMessage
    initial, resumed = StreamBarrier(), StreamBarrier()
    fake = ScriptedAgentStream((initial,), completed("resume-output", resumed))
    receipt = submit(platform, fake, "resume-initial")
    assert initial.entered.wait(10)
    accepted = enqueue(platform, "resume-admitted")
    future = enqueue(platform, "resume-future")
    platform.registry.stop("conversation-a")
    initial.release.set()
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
    settle(platform)
    threads.append_checkpoint_messages("conversation-a", [HumanMessage(content="Same A", id=accepted["submission_id"])])
    with admissions.transaction() as conn:
        conn.execute("UPDATE generation_passes SET state='interrupted',queue_state='paused' WHERE submission_id=?", (accepted["submission_id"],))
    with pytest.raises(ClientPlatformError, match="queue_pending"):
        execute(platform, "conversation.submit", "cannot-overtake", {"submission_id": fixture_id("overtake"), "text": "Overtake", "model_selection": {"provider_id": "fixture", "model_ref": "fixture/model"}})
    result = execute(platform, "conversation.resume", "resume-explicit", {"submission_id": fixture_id("resume-command"), "model_selection": {"provider_id": "fixture", "model_ref": "fixture/model"}})
    try:
        assert resumed.entered.wait(10)
        assert fake.calls[-1]["kind"] == "resume"
        assert future["submission_id"] not in [message.id for message in threads.get_latest_checkpoint_messages("conversation-a")]
        client_queue.acknowledge_consumed(platform.registry.get(result["execution_id"]), [accepted["submission_id"]])
        assert [item.state for item in settle(platform).items] == ["consumed", "paused"]
    finally:
        resumed.release.set()
        assert platform.registry.get(result["execution_id"]).producer_done.wait(10)


def test_snapshot_capacity_rejection_retains_existing_accepted_inputs(platform, monkeypatch):
    from row_bot.application.client_platform import ClientPlatformError
    barrier = StreamBarrier()
    receipt = submit(platform, ScriptedAgentStream((barrier,)), "capacity-initial")
    assert barrier.entered.wait(10)
    try:
        first = enqueue(platform, "capacity-one", "Retained first input")
        monkeypatch.setattr(client_queue, "_MAX_BYTES", 1)
        with pytest.raises(ClientPlatformError, match="queue_capacity"):
            enqueue(platform, "capacity-two", "Rejected second input")
        assert [message.id for message in client_queue._staged("conversation-a")[1]["messages"]] == [first["submission_id"]]
        assert [item.state for item in settle(platform).items] == ["queued", "cancelled"]
    finally:
        platform.registry.stop("conversation-a")
        barrier.release.set()
        assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)


def _with_a_design(monkeypatch):
    """conversation-a with a design, and what Row-Bot finds of it: its version and whether it is there."""
    from row_bot import conversation_resources as resources
    from row_bot.application import workspace_setup
    design = {"revision": "source-1", "available": True}
    monkeypatch.setattr(resources, "describe", lambda binding: resources.ResourceDescriptor(
        binding, "Synthetic resource", design["revision"], design["available"]))
    monkeypatch.setattr(workspace_setup, "generation_readiness", lambda *args: True)
    bound = resources.bind("conversation-a", "artifact", fixture_id("queue-artifact"), expected_revision="0", role="primary")
    return design, bound


def _write_target(binding, revision):
    return {"kind": binding.kind, "binding_id": binding.binding_id, "resource_id": binding.resource_id,
            "binding_revision": binding.revision, "resource_revision": revision}


@pytest.mark.parametrize("change", ["taken out", "deleted", "edited"])
def test_a_waiting_message_goes_after_an_edit_and_waits_when_its_design_is_gone(platform, monkeypatch, change):
    from row_bot import conversation_resources as resources
    design, bound = _with_a_design(monkeypatch)
    barrier = StreamBarrier()
    fake = ScriptedAgentStream(completed("resource-initial", barrier), completed("resource-queued"))
    went = threading.Event()

    def stream(text, *args, **kwargs):
        if text == "Use original resource":
            went.set()
        return fake.stream(text, *args, **kwargs)

    platform.stream_factory = stream
    receipt = platform._start("conversation-a", {"submission_id": fixture_id("resource-initial"), "text": "Original target", "model_selection": {"provider_id": "fixture", "model_ref": "fixture/model"}}, resume=False)
    assert barrier.entered.wait(10)
    queued = client_queue.enqueue(platform, "conversation-a", fixture_id("resource-queued"), "Use original resource")
    if change == "taken out":
        resources.unbind("conversation-a", bound.bindings[0].binding_id, expected_revision=bound.revision)
    elif change == "deleted":
        design["available"] = False
    else:
        design["revision"] = "source-2"  # By Row-Bot's own work, or by the person's hand.
    barrier.release.set()
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
    item = settle(platform).items[0]
    assert item.id == queued["submission_id"]
    if change == "edited":
        assert item.state not in {"paused", "queued"}
        assert went.wait(10)
    else:
        assert item.state == "paused" and item.editable
        assert len(fake.calls) == 1


@pytest.mark.parametrize("behind", ["the design's version", "the chat's version"])
def test_a_message_refused_over_a_version_goes_again_under_its_own_id(platform, monkeypatch, behind):
    design, bound = _with_a_design(monkeypatch)
    fake = ScriptedAgentStream(completed("after-the-edit"))
    platform.stream_factory = fake.stream

    def send(chat_revision, design_revision, text="Make it blue"):
        return platform.execute(owner_id="fixture-owner", idempotency_key=fixture_id("again:key"), target="conversation-a",
                                command={**command("conversation.submit", "again", {
                                    "submission_id": fixture_id("again"), "text": text,
                                    "model_selection": {"provider_id": "fixture", "model_ref": "fixture/model"},
                                    "write_targets": [_write_target(bound.bindings[0], design_revision)]}),
                                    "expected_revision": chat_revision})

    old = ("source-0", bound.revision) if behind == "the design's version" else ("source-1", "0")
    code = "resource_revision_conflict" if behind == "the design's version" else "revision_conflict"
    for _ in range(2):  # Asked again just as it was, it is refused as before.
        with pytest.raises(ValueError, match=f"^{code}$"):
            send(old[1], old[0])
    assert not fake.calls
    receipt = send(bound.revision, "source-1")
    assert receipt["status"] == "accepted"
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
    # Now it went: the same id only ever answers for that one message.
    assert send(bound.revision, "source-1")["submission_id"] == receipt["submission_id"]
    with pytest.raises(ValueError, match="idempotency_mismatch"):
        send(bound.revision, "source-2")
    assert len(fake.calls) == 1


@pytest.mark.parametrize("change", ["edited", "deleted"])
def test_an_edit_just_after_a_message_was_taken_does_not_stop_its_turn(platform, monkeypatch, change):
    from row_bot.application import attachment_context
    from contextlib import contextmanager
    design, bound = _with_a_design(monkeypatch)
    real = attachment_context.prepared_attachments

    @contextmanager
    def edited_meanwhile(*args, **kwargs):
        design.update({"revision": "source-2"} if change == "edited" else {"available": False})
        with real(*args, **kwargs) as value:
            yield value

    monkeypatch.setattr(attachment_context, "prepared_attachments", edited_meanwhile)
    fake = ScriptedAgentStream(completed("goes-on"))
    platform.stream_factory = fake.stream
    receipt = platform.execute(owner_id="fixture-owner", idempotency_key=fixture_id("taken:key"), target="conversation-a",
                               command={**command("conversation.submit", "taken", {
                                   "submission_id": fixture_id("taken"), "text": "Make it blue",
                                   "model_selection": {"provider_id": "fixture", "model_ref": "fixture/model"},
                                   "write_targets": [_write_target(bound.bindings[0], "source-1")]}),
                                   "expected_revision": bound.revision})
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
    assert len(fake.calls) == (1 if change == "edited" else 0)


def test_followup_received_during_queued_run_inherits_that_actual_generation(platform):
    initial, first, second = StreamBarrier(), StreamBarrier(), StreamBarrier()
    fake = ScriptedAgentStream(completed("handoff-initial", initial), completed("handoff-first", first), completed("handoff-second", second))
    submit(platform, fake, "handoff-initial")
    assert initial.entered.wait(10)
    one = enqueue(platform, "handoff-one")
    try:
        initial.release.set()
        assert first.entered.wait(10)
        two = enqueue(platform, "handoff-two")
        assert client_queue._row("conversation-a", two["submission_id"])["queue_source_generation_id"] == one["generation_id"]
        first.release.set()
        assert second.entered.wait(10)
        handle = platform.registry.active("conversation-a")[0]
        second.release.set()
        assert handle.producer_done.wait(10)
        assert [item.state for item in settle(platform).items] == ["consumed", "consumed"]
        assert [call["submission_id"] for call in fake.calls[1:]] == [one["submission_id"], two["submission_id"]]
    finally:
        platform.registry.stop("conversation-a")
        initial.release.set()
        first.release.set()
        second.release.set()


@pytest.mark.parametrize("exception,status,code", [
    (admissions.AdmissionError("queue_revision_conflict"), 409, "queue_revision_conflict"),
    (admissions.AdmissionError("queue_content_unavailable"), 503, "queue_content_unavailable"),
    (admissions.AdmissionError("invalid_queue_text"), 422, "invalid_queue_text"),
    (ValueError("PRIVATE synthetic owner error"), 503, "dependency_unavailable"),
])
def test_queue_api_errors_are_typed_and_never_leak_private_exception(client, monkeypatch, exception, status, code):
    def fail(*args, **kwargs):
        raise exception
    monkeypatch.setattr(client_queue, "read_queue", fail)
    response = client.get("/api/v1/conversations/conversation-a/queue")
    assert response.status_code == status
    assert response.json()["code"] == code
    assert "PRIVATE" not in response.text


def test_the_first_queue_read_never_races_a_writer_into_database_is_locked(tmp_path, monkeypatch):
    """B175: the first checkpoint read switched threads.db into WAL lazily, and that switch
    fails at once (no busy wait) while another connection writes, so a queue read 503'd."""
    from row_bot import threads

    path = tmp_path / "threads.db"
    monkeypatch.setattr(threads, "DB_PATH", str(path))
    threads._init_thread_db(raise_on_error=True)
    with closing(sqlite3.connect(path)) as probe:
        assert probe.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    writer = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    writer.execute("BEGIN IMMEDIATE")
    writer.execute("INSERT INTO thread_meta(thread_id, name) VALUES ('busy', 'Synthetic')")
    release = threading.Timer(0.2, lambda: writer.execute("COMMIT"))
    release.start()
    saver = threads._DeletionAwareSqliteSaver(threads._ManagedSqliteConnection(str(path)))
    try:
        assert saver.get_tuple({"configurable": {"thread_id": "fresh", "checkpoint_ns": "queue"}}) is None
    finally:
        release.join()
        writer.close()
        saver.conn.close()


def test_a_message_the_turn_read_never_waits_again_after_a_restart(platform):
    """A message sent while Row-Bot worked was read by that turn and answered. After the app restarted, it was
    listed again as "Continues when you resume" for good: recovery marked it paused, though it had nothing to
    resume and couldn't be removed. Found on the owner's profile (3 Nov)."""
    barrier = StreamBarrier()
    receipt = submit(platform, ScriptedAgentStream((barrier,)), "read-initial")
    assert barrier.entered.wait(10)
    handle = platform.registry.get(receipt["execution_id"])
    sent = enqueue(platform, "read-mid-turn", "Also make the workflow autonomous")
    try:
        assert [message.id for message in client_queue.take(handle, client_queue.waiting_for(handle))] == [
            sent["submission_id"]]
    finally:
        platform.registry.stop("conversation-a")
        barrier.release.set()
        assert handle.producer_done.wait(10)

    def waiting():
        return [item.id for item in client_queue.read_queue(platform, "conversation-a", waiting=True).items]

    with admissions.transaction() as conn:  # the process that read it is gone
        conn.execute("UPDATE generation_passes SET queue_epoch='old-process' WHERE submission_id=?",
                     (sent["submission_id"],))
    client_queue.recover_queue(platform.server_epoch)
    assert waiting() == []
    with admissions.transaction() as conn:  # as an earlier recovery left it
        conn.execute("UPDATE generation_passes SET queue_state='paused' WHERE submission_id=?", (sent["submission_id"],))
    assert waiting() == [sent["submission_id"]]
    client_queue.recover_queue(platform.server_epoch)
    assert waiting() == []
    assert client_queue.dispatch(platform, "conversation-a", automatic=True) is None


class _Quit(BaseException):
    """Row-Bot is gone at this very moment."""


def _waiting(service):
    return client_queue.read_queue(service, "conversation-a", waiting=True).items


def _in_chat(submission_id):
    from row_bot import threads
    return sum(message.id == submission_id for message in threads.get_latest_checkpoint_messages("conversation-a"))


def _finish_parent_only(service, monkeypatch, *texts, edit=""):
    """A finished reply with ``texts`` waiting behind it, none of them sent on yet."""
    barrier = StreamBarrier()
    fake = ScriptedAgentStream(completed("parent", barrier), *(completed(f"reply-{i}") for i in range(3)))
    receipt = submit(service, fake, "reserved-parent")
    assert barrier.entered.wait(10)
    with monkeypatch.context() as patch:
        patch.setattr(client_queue, "dispatch", lambda *args, **kwargs: None)
        try:
            ids = [enqueue(service, f"reserved-{i}", text)["submission_id"] for i, text in enumerate(texts)]
            if edit:
                client_queue.change(service, "conversation-a", ids[0], "0", text=edit)
        finally:
            barrier.release.set()
            assert service.registry.get(receipt["execution_id"]).producer_done.wait(10)
            settle(service)
    return fake, ids


def _quit_once_reserved(service, monkeypatch, **dispatch):
    """The next message's turn is reserved, and Row-Bot is gone before the chat has the message."""
    def quit_now(thread, payload, *, queue_record, **kwargs):
        admissions.reserve(thread, payload["submission_id"], queue_record["generation_id"],
                           queued_pass_id=queue_record["pass_id"])
        raise _Quit

    with monkeypatch.context() as patch:
        patch.setattr(service, "_start", quit_now)
        with pytest.raises(_Quit):
            client_queue.dispatch(service, "conversation-a", **dispatch)


def _send_each_once(service, fake, texts):
    """The person sends each waiting message: each is in the chat once and answered once."""
    for text in texts:
        item = _waiting(service)[0]
        assert (item.text, item.state, item.editable, item.removable) == (text, "paused", True, True)
        sent = execute(service, "conversation.queue.dispatch", f"send-{item.id}", {
            "submission_id": item.id, "expected_queue_revision": item.revision})
        assert service.registry.get(sent["execution_id"]).producer_done.wait(10)
        settle(service)
        assert _in_chat(item.id) == 1
        assert [call["submission_id"] for call in fake.calls].count(item.id) == 1
    assert _waiting(service) == ()


@pytest.mark.parametrize("case", ["as sent", "edited", "one behind", "sent by hand", "paused by 5.5.2"])
def test_a_message_that_never_reached_the_chat_waits_to_be_sent(platform, monkeypatch, case):
    """Row-Bot stopped after it reserved a waiting message's turn and before the chat had the message. The first
    start locked it and the second dropped it as read, though nothing had read it (#2132)."""
    texts = ["First", "Second"] if case == "one behind" else ["First"]
    fake, ids = _finish_parent_only(platform, monkeypatch, *texts, edit="First, edited" if case == "edited" else "")
    if case == "edited":
        texts = ["First, edited"]
    if case == "sent by hand":  # After an earlier restart nothing goes by itself: the person pressed Send now.
        platform.registry.server_epoch = "restart-zero"
        admissions.recover("restart-zero")
        item, = _waiting(platform)
        _quit_once_reserved(platform, monkeypatch, submission_id=item.id, expected_revision=item.revision)
    else:
        _quit_once_reserved(platform, monkeypatch, automatic=True)
    if case == "paused by 5.5.2":  # As its first start left it.
        with admissions.transaction() as conn:
            conn.execute("UPDATE generation_passes SET state='cancelled',terminal_status='cancelled',"
                         "queue_state='paused',queue_revision=queue_revision+1,queue_epoch='restart-zero' "
                         "WHERE submission_id=?", (ids[0],))

    for epoch in ("restart-one", "restart-two", "restart-three"):
        platform.registry.server_epoch = epoch
        admissions.recover(epoch)
        assert [(item.id, item.text, item.state, item.editable) for item in _waiting(platform)] == [
            (submission_id, text, "paused", True) for submission_id, text in zip(ids, texts, strict=True)]
        # Row-Bot never sends one by itself after a restart.
        assert client_queue.dispatch(platform, "conversation-a", automatic=True) is None
        assert len(fake.calls) == 1 and not any(map(_in_chat, ids))

    _send_each_once(platform, fake, texts)


def test_a_message_that_never_reached_the_chat_can_be_edited_or_discarded(platform, monkeypatch):
    fake, (submission_id,) = _finish_parent_only(platform, monkeypatch, "First")
    _quit_once_reserved(platform, monkeypatch, automatic=True)
    admissions.recover("restart-one")
    item, = _waiting(platform)
    client_queue.change(platform, "conversation-a", submission_id, item.revision, text="First, edited")
    admissions.recover("restart-two")
    item, = _waiting(platform)
    assert (item.text, item.editable) == ("First, edited", True)
    client_queue.change(platform, "conversation-a", submission_id, item.revision, remove=True)
    admissions.recover("restart-three")
    assert _waiting(platform) == ()
    assert len(fake.calls) == 1 and not _in_chat(submission_id)


@pytest.mark.parametrize("left_by", ["this version", "5.5.2"])
def test_a_message_the_chat_already_has_is_never_offered_or_sent_again(platform, monkeypatch, left_by):
    """Row-Bot stopped one step later: the chat has the message, and its turn never began."""
    from langchain_core.messages import HumanMessage
    from row_bot import threads
    fake, (submission_id,) = _finish_parent_only(platform, monkeypatch, "First")
    _quit_once_reserved(platform, monkeypatch, automatic=True)
    assert threads.append_checkpoint_messages("conversation-a", [HumanMessage(content="First", id=submission_id)])
    if left_by == "5.5.2":  # Its first start.
        with admissions.transaction() as conn:
            conn.execute("UPDATE generation_passes SET state='interrupted',terminal_status='interrupted',"
                         "queue_state='paused',queue_epoch='restart-zero' WHERE submission_id=?", (submission_id,))
    for epoch in ("restart-one", "restart-two", "restart-three"):
        admissions.recover(epoch)
        assert not any(item.editable or item.removable for item in _waiting(platform))
        assert client_queue.dispatch(platform, "conversation-a", automatic=True) is None
    row = client_queue._row("conversation-a", submission_id)
    with pytest.raises(admissions.AdmissionError):
        client_queue.dispatch(platform, "conversation-a", submission_id=submission_id,
                              expected_revision=str(row["queue_revision"]))
    assert _in_chat(submission_id) == 1 and len(fake.calls) == 1


@pytest.mark.parametrize("then", ["send it", "another message first", "restart"])
def test_a_message_the_chat_could_not_take_waits_to_be_sent(platform, monkeypatch, then):
    """No crash: the chat couldn't be written when the message's turn came. It was locked, and a restart, or
    another message sent meanwhile, kept it from ever being sent."""
    from row_bot import threads
    from row_bot.application.client_platform import ClientPlatformError
    fake, (submission_id,) = _finish_parent_only(platform, monkeypatch, "First")
    with monkeypatch.context() as patch:
        patch.setattr(threads, "append_checkpoint_messages", lambda *args, **kwargs: False)
        with pytest.raises(ClientPlatformError, match="checkpoint_unavailable"):
            client_queue.dispatch(platform, "conversation-a", automatic=True)
    assert [(item.id, item.state, item.editable) for item in _waiting(platform)] == [(submission_id, "paused", True)]
    if then == "another message first":  # Messages keep their order: the waiting one goes, or is discarded, first.
        with pytest.raises(ClientPlatformError, match="queue_pending"):
            submit(platform, fake, "sent-meanwhile")
    if then == "restart":
        for epoch in ("restart-one", "restart-two"):
            platform.registry.server_epoch = epoch
            admissions.recover(epoch)
    assert len(fake.calls) == 1 and not _in_chat(submission_id)
    _send_each_once(platform, fake, ["First"])


@pytest.mark.parametrize("read", ["has the message", "cannot be read"])
def test_a_turn_that_failed_to_begin_offers_its_message_again_only_when_the_chat_lacks_it(platform, monkeypatch, read):
    """The chat took the message and the turn then failed to begin, or the chat can't be read to tell."""
    from row_bot import threads
    fake, (submission_id,) = _finish_parent_only(platform, monkeypatch, "First")

    def fail(*args, **kwargs):
        raise admissions.AdmissionError("admission_conflict")

    with monkeypatch.context() as patch:
        if read == "has the message":
            patch.setattr(admissions, "admit", fail)
        else:
            def lose(*args, **kwargs):
                patch.setattr(threads.checkpointer, "get_tuple", unreadable)
                return False

            real = threads.checkpointer.get_tuple

            def unreadable(config):
                if config["configurable"].get("checkpoint_ns"):
                    return real(config)
                raise sqlite3.OperationalError("disk I/O error")

            patch.setattr(threads, "append_checkpoint_messages", lose)
        with pytest.raises(Exception):
            client_queue.dispatch(platform, "conversation-a", automatic=True)
    item, = _waiting(platform)
    assert (item.id, item.editable, item.removable) == (submission_id, False, False)
    assert _in_chat(submission_id) == (read == "has the message") and len(fake.calls) == 1
    if read == "cannot be read":  # The next start could read it, and settles it.
        admissions.recover("restart-one")
        _send_each_once(platform, fake, ["First"])
