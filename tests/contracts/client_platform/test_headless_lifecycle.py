"""Independent acceptance barriers against real services and durable stores."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.sqlite import SqliteSaver
import pytest

from tests.fixtures.tasks import fresh_tasks_module
from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream, StreamBarrier, fixture_id

pytestmark = pytest.mark.contract


@pytest.fixture
def platform(tmp_path, monkeypatch, reload_for_data_dir):
    from row_bot import threads, agent_profiles
    from row_bot.application import client_platform
    from row_bot.projection.conversation import ConversationProjection
    from row_bot.runtime.executions import GenerationRuntimeRegistry
    from row_bot.projection import conversation as projection_owner
    from row_bot.runtime import executions as runtime_owner
    from row_bot.tools import registry as tool_registry
    from tests.helpers.turn_workers import join_turn_workers, running_turn_workers, settle_activity_log

    before = running_turn_workers()
    fresh_tasks_module(tmp_path, reload_for_data_dir)
    monkeypatch.setattr(agent_profiles, "_SCHEMA_READY", False)
    monkeypatch.setattr(threads, "DB_PATH", str(tmp_path / "threads.db"))
    monkeypatch.setattr(threads, "DATA_DIR", tmp_path)
    monkeypatch.setattr(threads, "_MEDIA_DIR", tmp_path / "media")
    monkeypatch.setattr(threads, "_THREAD_UI_DIR", tmp_path / "thread_ui")
    original_config = tool_registry.get_tool_config
    monkeypatch.setattr(tool_registry, "get_tool_config", lambda name, key, default=None:
                        str(tmp_path / "workspace") if (name, key) == ("filesystem", "workspace_root")
                        else original_config(name, key, default))
    threads._ensure_thread_db()
    for name in ("conversation-a", "conversation-b"):
        with sqlite3.connect(threads.DB_PATH) as connection:
            connection.execute("INSERT INTO thread_meta(thread_id,name) VALUES(?,?)", (name, name))
    registry = GenerationRuntimeRegistry()
    projection = ConversationProjection(registry.server_epoch)
    monkeypatch.setattr(client_platform, "generation_registry", registry)
    monkeypatch.setattr(client_platform, "conversation_projection", projection)
    monkeypatch.setattr(runtime_owner, "generation_registry", registry)
    monkeypatch.setattr(projection_owner, "conversation_projection", projection)
    with SqliteSaver.from_conn_string(str(tmp_path / "checkpoint.db")) as checkpointer:
        monkeypatch.setattr(threads, "checkpointer", checkpointer)
        service = client_platform.ClientPlatformService()
        yield service
        registry.shutdown()
        for handle in registry.active():
            assert handle.producer_done.wait(10), "Fixture left a producer running"
        # A turn's thread goes on after its handle is done (queue, follow-ups, goals): it ends
        # while this test's databases are still the ones bound.
        assert not join_turn_workers(before, 10), "Fixture left a turn thread running"
        assert settle_activity_log(), "Fixture left activity log rows unwritten"
        # Leaving the block closes the checkpointer a page refresh may still read.
        assert client_platform.settle_background(10), "Fixture left background work running"


def command(kind: str, label: str, payload: dict | None = None, revision: str = "0") -> dict:
    return {"command_id": fixture_id(label + ":command"), "client_session_id": fixture_id("client-a"),
            "type": kind, "expected_revision": revision, "payload": payload or {}}


def test_profile_chat_create_binds_enabled_profile_and_rejects_disabled(platform):
    from row_bot import agent_profiles, threads
    from row_bot.application.client_platform import ClientPlatformError

    profile = agent_profiles.save_agent_profile({
        "slug": "fixture_writer", "display_name": "Fixture Writer",
        "description": "Fixture only", "instructions": "Private fixture instructions",
        "skill_policy_json": {"skills_override": ["fixture-skill"]},
        "enabled": True,
    })
    created = platform._execute(command("conversation.create", "profile-chat", {
        "title": "Fixture Writer chat", "agent_profile_id": profile["id"],
    }), "new")
    assert created["status"] == "completed"
    assert threads._get_thread_agent_profile(created["conversation_id"]) == {
        "id": profile["id"], "slug": profile["slug"],
    }
    assert threads.get_thread_skills_override(created["conversation_id"]) == ["fixture-skill"]
    assert created["revision"] == str(
        threads.get_thread_composer_context(created["conversation_id"])["client_revision"]
    )
    agent_profiles.save_agent_profile({**profile, "enabled": False})
    with pytest.raises(ClientPlatformError, match="invalid_command"):
        platform._execute(command("conversation.create", "disabled-profile-chat", {
            "agent_profile_id": profile["id"],
        }), "new")


def test_library_categories_follow_shared_thread_classification(platform, monkeypatch):
    from row_bot import threads

    with sqlite3.connect(threads.DB_PATH) as connection:
        connection.execute(
            "UPDATE thread_meta SET thread_type = 'code' WHERE thread_id = 'conversation-a'"
        )
        connection.execute(
            "INSERT INTO thread_meta(thread_id,name,project_id) VALUES(?,?,?)",
            ("conversation-design", "Synthetic design", "synthetic-project"),
        )
    monkeypatch.setattr(threads, "get_workflow_thread_ids", lambda: {"conversation-b"})

    page = platform.list_conversations()
    assert {row["id"]: row["category"] for row in page["items"]} == {
        "conversation-a": "code",
        "conversation-b": "workflow",
        "conversation-design": "designer",
    }
    assert platform.get_conversation("conversation-a")["category"] == "code"


def test_conversation_delete_receipt_discloses_safe_cleanup_warnings(platform, monkeypatch):
    from row_bot import thread_cleanup

    monkeypatch.setattr(
        thread_cleanup,
        "delete_thread",
        lambda target: thread_cleanup.ThreadDeletionResult(
            thread_id=target,
            deleted=True,
            retained_sandbox=True,
            warnings=("Some Developer state could not be reconciled.",),
        ),
    )
    result = platform._execute(command("conversation.delete", "safe-cleanup"), "conversation-a")
    assert result["status"] == "DeleteCompleted"
    assert result["deletion_warnings"] == ["Some Developer state could not be reconciled."]
    assert result["retained_developer_work"] is True


def submit(service, fake: ScriptedAgentStream, label: str = "submission") -> dict:
    service.stream_factory = fake.stream
    service.resume_factory = fake.resume
    return service.execute(owner_id="fixture-owner", idempotency_key=fixture_id(label + ":key"),
                           target="conversation-a", command=command("conversation.submit", label, {
                               "submission_id": fixture_id(label), "text": "Identical synthetic input",
                               "attachment_refs": [],
                               "model_selection": {"provider_id": "fixture", "model_ref": "fixture/model"}}))


def test_f_p01_exact_submission_and_native_assistant_identity(platform):
    from row_bot.threads import get_latest_checkpoint_messages

    native_id = fixture_id("native-assistant")
    fake = ScriptedAgentStream((("token", "Synthetic output"),
                               CheckpointCommit((AIMessage(content="Synthetic output", id=native_id),), native_id),
                               ("done", "Synthetic output")))
    receipt = submit(platform, fake)
    handle = platform.registry.get(receipt["execution_id"])
    assert handle.producer_done.wait(10)
    rows = platform.snapshot("conversation-a")["rows"]
    assert [row["id"] for row in rows] == ["user:submission:" + fixture_id("submission"),
                                          "assistant:checkpoint:" + native_id]
    assert [message.id for message in get_latest_checkpoint_messages("conversation-a")] == [fixture_id("submission"), native_id]
    assert len(fake.calls) == 1
    assert fake.external_call_count == 0


def test_a_message_moves_its_chat_to_the_top_of_the_list_as_does_the_reply(platform):
    """The chats list follows activity: yesterday's chat that gets a message comes first (5.3.1)."""
    from row_bot import threads

    def order() -> list[str]:  # The chats list's own order (thread_meta by updated_at).
        with sqlite3.connect(threads.DB_PATH) as connection:
            return [row[0] for row in connection.execute("SELECT thread_id FROM thread_meta ORDER BY updated_at DESC")]

    with sqlite3.connect(threads.DB_PATH) as connection:
        connection.execute("UPDATE thread_meta SET updated_at='2026-10-28T09:00:00' WHERE thread_id='conversation-a'")
        connection.execute("UPDATE thread_meta SET updated_at='2026-10-29T08:00:00' WHERE thread_id='conversation-b'")
    assert order()[:2] == ["conversation-b", "conversation-a"]
    native_id = fixture_id("native-assistant")
    barrier = StreamBarrier()  # The reply waits until the list is checked.
    fake = ScriptedAgentStream((barrier, ("token", "Synthetic output"),
                               CheckpointCommit((AIMessage(content="Synthetic output", id=native_id),), native_id),
                               ("done", "Synthetic output")))
    receipt = submit(platform, fake)
    handle = platform.registry.get(receipt["execution_id"])
    assert barrier.entered.wait(10)
    assert order()[:2] == ["conversation-a", "conversation-b"]  # On sending.
    with sqlite3.connect(threads.DB_PATH) as connection:  # The other chat moves past it meanwhile.
        connection.execute("UPDATE thread_meta SET updated_at='2026-10-28T09:00:00' WHERE thread_id='conversation-a'")
    assert order()[:2] == ["conversation-b", "conversation-a"]
    barrier.release.set()
    assert handle.producer_done.wait(10)
    assert order()[:2] == ["conversation-a", "conversation-b"]  # The reply brings it up again.


def test_f_p03_snapshot_during_stream_keeps_public_delta_and_no_reexecution(platform):
    barrier = StreamBarrier()
    fake = ScriptedAgentStream((("token", "Visible before checkpoint"), barrier))
    receipt = submit(platform, fake, "live-snapshot")
    handle = platform.registry.get(receipt["execution_id"])
    try:
        assert barrier.entered.wait(10)
        first = platform.snapshot("conversation-a")
        second = platform.snapshot("conversation-a")
        texts = [block.get("text", "") for row in second["rows"] for block in row.get("blocks", [])]
        assert "Visible before checkpoint" in texts
        assert first["projection_revision"] == second["projection_revision"]
        assert len(fake.calls) == 1
    finally:
        platform.registry.stop("conversation-a")
        barrier.release.set()
        assert handle.producer_done.wait(10)


def test_f_r09_stop_acknowledgement_cannot_release_uninterruptible_producer(platform):
    barrier = StreamBarrier()
    fake = ScriptedAgentStream((("token", "Before blocking effect"), barrier, ("done", "Must not publish")))
    receipt = submit(platform, fake, "uninterruptible")
    handle = platform.registry.get(receipt["execution_id"])
    try:
        assert barrier.entered.wait(10)
        platform.registry.stop("conversation-a")
        assert handle.view()["status"] == "stopping"
        assert handle.view()["cancel_requested"] is True
        assert handle.view()["quiesced"] is False
        assert handle in platform.registry.active("conversation-a")
        assert not fake.quiesced.is_set()
    finally:
        barrier.release.set()
        assert handle.producer_done.wait(10)
    assert handle.view()["status"] == "stopped"
    assert not platform.registry.active("conversation-a")
    assert ("done", "Must not publish") not in fake.events


def test_interrupted_producer_never_rewritten_as_completed(platform):
    fake = ScriptedAgentStream((("error", "Synthetic failure"),))
    receipt = submit(platform, fake, "provider-error")
    handle = platform.registry.get(receipt["execution_id"])
    assert handle.producer_done.wait(10)
    assert handle.view()["status"] == "interrupted"


def test_f_p04_same_key_concurrent_different_target_is_one_immutable_binding(platform):
    barrier = threading.Barrier(2)
    request = command("conversation.rename", "same-key", {"title": "Renamed fixture"})

    def execute(target):
        from row_bot.application.client_platform import ClientPlatformError

        barrier.wait(timeout=10)
        try:
            return platform.execute(owner_id="fixture-owner", idempotency_key=fixture_id("same-key"),
                                    target=target, command=request)
        except ClientPlatformError as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(execute, ["conversation-a", "conversation-b"]))
    assert results.count("idempotency_mismatch") == 1
    assert sum(platform.get_conversation(name)["title"] == "Renamed fixture"
               for name in ("conversation-a", "conversation-b")) == 1


def test_f_p04_response_loss_replays_receipt_before_revision_check(platform):
    request = command("conversation.rename", "response-loss", {"title": "Stable rename"})
    kwargs = {"owner_id": "fixture-owner", "idempotency_key": fixture_id("response-loss:key"),
              "target": "conversation-a", "command": request}
    first = platform.execute(**kwargs)
    assert platform.get_conversation("conversation-a")["revision"] == "1"
    assert platform.execute(**kwargs) == first
    assert platform.get_conversation("conversation-a")["revision"] == "1"


def test_f_p04_owner_receipt_replay_survives_transport_session_change(platform):
    request = command("conversation.rename", "owner-response-loss", {"title": "One owner rename"})
    kwargs = {"owner_id": "fixture-owner", "idempotency_key": fixture_id("owner-response-loss:key"),
              "target": "conversation-a", "command": request}
    first = platform.execute(**kwargs)
    second_request = {**request, "client_session_id": fixture_id("client-b")}
    assert platform.execute(**{**kwargs, "command": second_request}) == first
    assert platform.get_conversation("conversation-a")["revision"] == "1"


def test_f_p05_complete_transcript_pagination_preserves_every_native_id(platform):
    from row_bot.threads import append_checkpoint_messages

    ids = [fixture_id(f"history:{index}") for index in range(1005)]
    append_checkpoint_messages("conversation-a", [HumanMessage(content=f"Synthetic history {index}", id=identity)
                                                  for index, identity in enumerate(ids)])
    seen = []
    cursor = None
    while True:
        page = platform.transcript("conversation-a", limit=73, cursor=cursor)
        assert len(page["rows"]) <= 73
        seen.extend(row["message_id"] for row in page["rows"])
        if not page["has_more"]:
            break
        assert page["next_cursor"] != cursor
        cursor = page["next_cursor"]
    assert seen == ids


def test_f_p03_subscribers_have_independent_replay_and_expired_history_resets(platform):
    projection = platform.projection
    projection.MAX_EVENTS = 3
    before = platform.snapshot("conversation-a")
    cursor = before["cursor"]
    def delta(text):
        return {"pass_id": fixture_id("replay-pass"), "segment_id": fixture_id("replay-segment"),
                "row_id": "assistant:live:" + fixture_id("replay-pass") + ":" + fixture_id("replay-segment"),
                "render_revision": "1", "public_text_delta": text}
    for index in range(3):
        projection.publish("conversation-a", "transcript.delta", delta(str(index)))
    first = platform.events_since("conversation-a", cursor)
    second = platform.events_since("conversation-a", cursor)
    assert first == second
    assert len(first["events"]) == 3
    projection.publish("conversation-a", "transcript.delta", delta("fourth"))
    stale = platform.events_since("conversation-a", cursor)
    assert stale["snapshot_required"] is True
    assert stale["events"] == []


def test_f_u07_captured_workspace_beats_unrelated_legacy_execution_context(tmp_path, monkeypatch):
    from row_bot import conversation_resources, threads
    from row_bot.developer import storage, tool_context
    from row_bot.developer.state import DeveloperWorkspace

    monkeypatch.setattr(threads, "DB_PATH", str(tmp_path / "threads.db"))
    monkeypatch.setattr(storage, "DEVELOPER_DIR", tmp_path / "developer")
    monkeypatch.setattr(storage, "WORKSPACES_PATH", tmp_path / "developer" / "workspaces.json")
    threads._ensure_thread_db()
    with sqlite3.connect(threads.DB_PATH) as connection:
        connection.execute("INSERT INTO thread_meta(thread_id,name) VALUES('bound-thread','Fixture')")
    for workspace in ("bound-workspace", "unrelated-workspace"):
        storage.save_workspace(DeveloperWorkspace(id=workspace, name=workspace, path=str(tmp_path / workspace)))
    conversation_resources.bind("bound-thread", "workspace", "bound-workspace", expected_revision=0)
    tokens = tool_context.set_context(workspace_id="unrelated-workspace", thread_id="different-thread")
    try:
        with conversation_resources.execution_context("bound-thread"):
            assert tool_context.get_workspace_id() == "bound-workspace"
        assert tool_context.get_workspace_id() == "unrelated-workspace"
    finally:
        tool_context.reset_context(tokens)
