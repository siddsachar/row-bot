"""The retained checkpoint owner supports bounded reads and stable upgrades."""
from __future__ import annotations

import base64
import json
import io
from concurrent.futures import ThreadPoolExecutor

import pytest

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from tests.contracts.client_platform.test_headless_lifecycle import platform, submit  # noqa: F401
from tests.helpers.client_platform_fakes import ScriptedAgentStream


def test_public_reads_skip_large_checkpoint_blob_without_deserializing(platform, monkeypatch):
    from row_bot import threads
    from row_bot.runtime.checkpoint_reader import BlobReader
    messages = [HumanMessage(content="Synthetic" * 20000, id=f"history-{index}") for index in range(45)]
    messages.append(AIMessage(content="Unicode 😀\n" * 45000, id="target-native"))
    assert threads.append_checkpoint_messages("conversation-a", messages)
    platform.snapshot("conversation-a")
    reads = []
    original = BlobReader._read
    def read(self, size):
        reads.append(size)
        return original(self, size)
    monkeypatch.setattr(BlobReader, "_read", read)
    monkeypatch.setattr(threads.checkpointer, "get_tuple", lambda *_: (_ for _ in ()).throw(AssertionError("full checkpoint load")))
    assert platform.transcript("conversation-a", limit=7)["has_more"]
    cursor, chunks = None, []
    while True:
        page = platform.lazy_content("conversation-a", "target-native", cursor=cursor)
        chunks.append(base64.b64decode(page["data"]))
        if not page["has_more"]:
            break
        cursor = page["next_cursor"]
    assert json.loads(b"".join(chunks))[0]["text"] == messages[-1].content
    assert max(reads) <= 1024


def test_legacy_identity_migration_preserves_content_ids_and_order_once(platform):
    from row_bot import threads
    from langgraph.checkpoint.base import empty_checkpoint
    old = [HumanMessage(content="same"), AIMessage(content="same", id="preserved-ai"),
           ToolMessage(content="Tool result", tool_call_id="preserved-call")]
    checkpoint = empty_checkpoint()
    checkpoint["channel_values"] = {"messages": old}
    checkpoint["channel_versions"] = {"messages": "00000000000000000000000000000001.0000000000000000"}
    threads.checkpointer.put({"configurable": {"thread_id": "conversation-a", "checkpoint_ns": ""}}, checkpoint,
                            {"source": "input", "step": 0}, checkpoint["channel_versions"])
    with ThreadPoolExecutor(max_workers=2) as pool:
        revisions = list(pool.map(threads.migrate_checkpoint_message_ids, ["conversation-a"] * 2))
    assert revisions[0] == revisions[1]
    migrated = threads.get_latest_checkpoint_messages("conversation-a")
    assert all(message.id for message in migrated)
    assert migrated[1].id == "preserved-ai"
    assert migrated[2].tool_call_id == "preserved-call"
    for before, after in zip(old, migrated):
        assert before.model_dump(exclude={"id"}) == after.model_dump(exclude={"id"})
    assert [row["message_id"] for row in platform.transcript("conversation-a")["rows"]] == [message.id for message in migrated]


@pytest.mark.slow
def test_active_large_stream_uses_lazy_projection_and_keeps_native_completion(platform):
    from tests.contracts.client_platform.test_headless_lifecycle import submit
    from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream, StreamBarrier
    text = "Synthetic 😀\n" * 180000
    barrier = StreamBarrier()
    fake = ScriptedAgentStream((("token", text), barrier,
        CheckpointCommit((AIMessage(content=text, id="large-final-native"),), "large-final-native"), ("done", text)))
    accepted = submit(platform, fake, "large-live")
    handle = platform.registry.get(accepted["execution_id"])
    try:
        assert barrier.entered.wait(20)
        snap = platform.snapshot("conversation-a")
        live = next(row for row in snap["rows"] if row["id"].startswith("assistant:live:"))
        assert live["content_status"] == "lazy"
        assert len(json.dumps(snap["rows"]).encode()) <= platform.projection.MAX_CONTENT_BYTES
        page = platform.lazy_content("conversation-a", live["content_ref"])
        assert len(base64.b64decode(page["data"])) <= 65536
    finally:
        barrier.release.set()
        assert handle.producer_done.wait(20)
    assert handle.status == "completed"
    assert any(row["message_id"] == "large-final-native" for row in platform.transcript("conversation-a")["rows"])


def test_large_block_and_tool_identity_sets_are_lazy_without_metadata_loss(platform):
    from row_bot import threads
    content = [{"type": "text", "text": f"Synthetic block {index}"} for index in range(5000)]
    calls = [{"id": f"native-call-{index}", "name": "synthetic", "args": {}} for index in range(500)]
    assert threads.append_checkpoint_messages("conversation-a", [AIMessage(content=content, tool_calls=calls, id="many-blocks")])
    row = platform.transcript("conversation-a")["rows"][0]
    assert row["content_status"] == "lazy" and row["tool_call_ids"] == []
    def read_all(reference):
        cursor, chunks = None, []
        while True:
            page = platform.lazy_content("conversation-a", reference, cursor=cursor)
            chunks.append(base64.b64decode(page["data"]))
            if not page["has_more"]:
                return json.loads(b"".join(chunks))
            cursor = page["next_cursor"]
    assert read_all(row["content_ref"]) == content
    assert read_all(row["tool_calls_ref"]) == [call["id"] for call in calls]


def test_a_live_step_says_it_scripts_a_mac_app_and_never_the_command(platform):
    """What the chat's line "macOS may be asking for permission" reads (T29); its client test uses the same text."""
    accepted = submit(platform, ScriptedAgentStream((
        ("tool_call", {"name": "run_command", "raw_name": "run_command", "tool_call_id": "call-script",
                       "args": {"command": "osascript -e 'tell application \"System Events\" to keystroke \"secret\"'"}}),
        ("tool_done", {"name": "run_command", "tool_call_id": "call-script", "content": "ok"}),
        ("done", "Finished"),
    )), "script-turn")
    assert platform.registry.get(accepted["execution_id"]).producer_done.wait(10)
    steps = [event["payload"] for event in platform.events_since("conversation-a", "0")["events"]
             if event["type"] == "tool.activity"]
    assert steps[0]["safe_input"] == '{"scripts_app":true}'
    assert "secret" not in json.dumps(steps)


def test_a_saved_step_says_it_scripts_a_mac_app_and_never_the_command(platform):
    """A step the chat re-reads while it runs says why it may be waiting, as it did live (T29)."""
    from row_bot import threads

    script = "osascript -e 'tell application \"System Events\" to keystroke \"secret\"'" + " " * 2000
    assert threads.append_checkpoint_messages("conversation-a", [AIMessage(content="", id="tool-owner", tool_calls=[
        {"id": "call-script", "name": "run_command", "args": {"command": script}},
        {"id": "call-other", "name": "run_command", "args": {"command": "sleep 60"}},
    ])])
    items = platform.transcript("conversation-a")["rows"][0]["traces"][0]["items"]
    assert [(item["status"], item["safe_input"]) for item in items] == [
        ("pending", '{"scripts_app":true}'), ("pending", "")]


def test_reloaded_trace_reads_only_reviewed_tool_arguments(platform):
    from row_bot import threads

    assert threads.append_checkpoint_messages(
        "conversation-a",
        [
            AIMessage(
                content="",
                id="tool-owner",
                tool_calls=[{
                    "id": "call-safe",
                    "name": "fixture_tool",
                    "args": {
                        "limit": 3,
                        "statuses": ["running", "completed"],
                        "path": "C:/private/secret.txt",
                        "token": "do-not-project",
                    },
                }],
            ),
            ToolMessage(
                content="Synthetic public result",
                id="tool-result",
                tool_call_id="call-safe",
            ),
        ],
    )

    trace = platform.transcript("conversation-a")["rows"][0]["traces"][0]["items"][0]
    assert trace["safe_input"] == '{"limit":3,"statuses":["running","completed"]}'
    assert "private" not in json.dumps(trace)
    assert "do-not-project" not in json.dumps(trace)


def test_reloaded_steps_run_through_tool_invoke_keep_their_tool_and_video_cards(platform):
    """A discovered tool runs through tool_invoke: after a reload its step still names that tool and its
    video edit and video project cards still show, as they did live (not only the recording's)."""
    from row_bot import threads

    def invoked(call: str, tool: str) -> dict:
        return {"id": call, "name": "tool_invoke", "args": {"name": tool, "arguments": {"inputs": ["rec-1a2b3c4d"]}}}

    assert threads.append_checkpoint_messages("conversation-a", [
        AIMessage(content="", id="video-owner", tool_calls=[
            {"id": "call-record", "name": "computer_record", "args": {"action": "stop"}},
            invoked("call-trim", "edit_video"),
            invoked("call-zoom", "edit_video"),
            invoked("call-project", "video"),
        ]),
        ToolMessage(content="Recording rec-1a2b3c4d: saved 0:42 of the screen.", id="r-record",
                    tool_call_id="call-record"),
        ToolMessage(content="Video edit edit-0a1b2c3d: saved 0:30 of video to this chat's files as trimmed.mp4.",
                    id="r-trim", tool_call_id="call-trim", name="tool_invoke"),
        ToolMessage(content="Approval: asked; approved by you\nVideo edit edit-0a1b2c3e: saved 0:30 of video.",
                    id="r-zoom", tool_call_id="call-zoom", name="tool_invoke"),
        ToolMessage(content='Video project vid-0a1b2c3f: "Demo", version 1 of 1, 2 scenes, made.',
                    id="r-project", tool_call_id="call-project", name="tool_invoke"),
    ])

    items = [item for group in platform.transcript("conversation-a")["rows"][0]["traces"] for item in group["items"]]
    cards = [(item["specialization"] or {}).get("kind") for item in items]
    assert cards == ["recording", "video_edit", "video_edit", "video_project"]
    assert [item["specialization"].get(key) for item, key in zip(items[1:], ("edit_id", "edit_id", "project_id"))] == [
        "edit-0a1b2c3d", "edit-0a1b2c3e", "vid-0a1b2c3f"]
    assert "tool_invoke" not in json.dumps(items)
    assert "rec-1a2b3c4d" not in json.dumps([item["safe_input"] for item in items])


def test_reloaded_trace_restores_only_opaque_generated_media_metadata(platform):
    from row_bot import threads
    from row_bot.api.v1.schemas import TranscriptPage
    from row_bot.application.attachments import register_attachment

    media = register_attachment(
        "conversation-a", "generated.png", b"\x89PNG\r\n\x1a\nsynthetic"
    )
    assert threads.append_checkpoint_messages(
        "conversation-a",
        [
            AIMessage(
                content="",
                id="media-owner",
                tool_calls=[{"id": "media-call", "name": "image_gen", "args": {}}],
            ),
            ToolMessage(
                content="Synthetic image generated",
                id="media-result",
                tool_call_id="media-call",
                additional_kwargs={
                    "platform_media": [
                        {
                            "type": "media.available",
                            "payload": {
                                "media_ref": media["attachment_ref"],
                                "mime_type": media["mime_type"],
                                "private": "must-not-project",
                            },
                        }
                    ],
                    "private": "must-not-project",
                },
            ),
        ],
    )

    transcript = platform.transcript("conversation-a")
    TranscriptPage.model_validate(transcript)
    trace = transcript["rows"][0]["traces"][0]["items"][0]
    assert trace["specialization"] == {
        "kind": "media",
        "skill_id": "",
        "display_name": "",
        "source": "",
        "newly_active": None,
        "evicted_skill_id": "",
        "agent_runs": [],
        "media_kind": "attachment",
        "media": [
            {
                "media_ref": media["attachment_ref"],
                "mime_type": "image/png",
            }
        ],
        "error_code": "",
    }
    assert all("media" not in row and "media_error" not in row for row in transcript["rows"])
    assert "must-not-project" not in json.dumps(trace)


def test_reloaded_media_names_its_picture_by_its_title_or_prompt_and_nothing_else(platform):
    from row_bot import threads
    from row_bot.api.v1.schemas import TranscriptPage
    from row_bot.application.attachments import register_attachment

    def made(call: str, name: str, args: dict) -> list:
        media = register_attachment("conversation-a", "generated-image.png", b"\x89PNG\r\n\x1a\nsynthetic")
        return [
            AIMessage(content="", id=f"{call}-owner", tool_calls=[{"id": call, "name": name, "args": args}]),
            ToolMessage(content="Generated the image", id=f"{call}-result", tool_call_id=call, additional_kwargs={
                "platform_media": [{"type": "media.available", "payload": {
                    "media_ref": media["attachment_ref"], "mime_type": media["mime_type"]}}]}),
        ]

    assert threads.append_checkpoint_messages("conversation-a", [
        *made("fox", "generate_image", {"prompt": "A fox in a misty\n  forest at dawn",
                                         "reference_image": "private-path-must-not-project"}),
        *made("long", "generate_image", {"prompt": "word " * 600}),
        *made("other", "image_gen", {"prompt": "a prompt only a media tool may show"}),
        # F8: a picture the reply calls "Red Lighthouse at Sunset" is named so, not "Change only the time of…".
        *made("titled", "edit_image", {"prompt": "Change only the time of day in this existing picture",
                                       "title": "Red Lighthouse at Sunset"}),
        *made("blank", "generate_image", {"title": "  ", "prompt": "A blank title names nothing"}),
    ])

    transcript = platform.transcript("conversation-a")
    TranscriptPage.model_validate(transcript)
    media = [item["specialization"]["media"][0] for row in transcript["rows"]
             for group in row.get("traces") or [] for item in group["items"]]
    assert media[0]["prompt"] == "A fox in a misty forest at dawn"
    assert len(media[1]["prompt"]) <= 1000 and media[1]["prompt"].startswith("word word")
    assert "prompt" not in media[2]
    assert media[3]["prompt"] == "Red Lighthouse at Sunset"
    assert media[4]["prompt"] == "A blank title names nothing"
    shown = json.dumps(transcript)
    assert "private-path-must-not-project" not in shown
    assert "a prompt only a media tool may show" not in shown


def test_reloaded_trace_keeps_generated_media_failure_under_closed_code(platform):
    from row_bot import threads
    from row_bot.api.v1.schemas import TranscriptPage

    assert threads.append_checkpoint_messages(
        "conversation-a",
        [
            AIMessage(
                content="",
                id="media-error-owner",
                tool_calls=[{"id": "media-error-call", "name": "image_gen", "args": {}}],
            ),
            ToolMessage(
                content="Synthetic operation complete",
                id="media-error-result",
                tool_call_id="media-error-call",
                additional_kwargs={
                    "platform_media": [
                        {
                            "type": "media.error",
                            "payload": {
                                "code": "media_unavailable",
                                "private": "must-not-project",
                            },
                        }
                    ]
                },
            ),
        ],
    )

    transcript = platform.transcript("conversation-a")
    TranscriptPage.model_validate(transcript)
    trace = transcript["rows"][0]["traces"][0]["items"][0]
    assert trace["specialization"]["media_kind"] == "unavailable"
    assert trace["specialization"]["error_code"] == "media_unavailable"
    assert trace["specialization"]["media"] == []
    assert all("media" not in row and "media_error" not in row for row in transcript["rows"])
    assert "must-not-project" not in json.dumps(trace)


def test_a_chat_whose_latest_rows_start_with_media_results_still_opens(platform):
    """A long video chat wouldn't open: the newest hundred messages began with two generated-media
    results whose tool call was just older, and their media failed the closed row (503 on every open)."""
    from row_bot import threads
    from row_bot.api.v1.schemas import Snapshot
    from row_bot.application.attachments import register_attachment

    media = register_attachment("conversation-a", "scene.png", b"\x89PNG\r\n\x1a\nsynthetic")
    results = [
        ToolMessage(content="Synthetic scene rendered", id=f"scene-result-{index}", tool_call_id=f"scene-call-{index}",
                    additional_kwargs={"platform_media": [{"type": "media.available", "payload": {
                        "media_ref": media["attachment_ref"], "mime_type": media["mime_type"]}}]})
        for index in range(2)
    ]
    later = [message for index in range(49) for message in (
        HumanMessage(content=f"Next scene {index}", id=f"ask-{index}"),
        AIMessage(content=f"Scene {index} is ready", id=f"answer-{index}"))]
    assert threads.append_checkpoint_messages("conversation-a", [
        AIMessage(content="", id="scenes-owner", tool_calls=[
            {"id": f"scene-call-{index}", "name": "image_gen", "args": {}} for index in range(2)]),
        *results, *later])

    snapshot = Snapshot.model_validate(platform.snapshot("conversation-a"))
    assert [row.id for row in snapshot.rows[:2]] == ["tool:checkpoint:scene-result-0", "tool:checkpoint:scene-result-1"]


def test_checkpoint_container_work_and_depth_are_explicitly_bounded(monkeypatch):
    """A read may walk a checkpoint a few times over, never without end."""
    import msgpack
    from row_bot.runtime.checkpoint_reader import BlobReader
    monkeypatch.setattr(BlobReader, "MAX_NODES", 32)
    reader = BlobReader(io.BytesIO(msgpack.packb([None] * 1000)), "synthetic")
    for _ in range(BlobReader.NODES_PER_BYTE):
        reader.end(0)
    with pytest.raises(ValueError, match="checkpoint_read_limit"):
        reader.end(0)
    nested = None
    for _ in range(70):
        nested = [nested]
    reader = BlobReader(io.BytesIO(msgpack.packb(nested)), "synthetic")
    with pytest.raises(ValueError, match="checkpoint_format_invalid"):
        reader.end(0)


def test_a_turn_in_a_very_long_chat_finishes_instead_of_reading_as_interrupted(platform, monkeypatch):
    """Saving a reply finds it in the whole chat; a chat past the flat read budget (hours of tool calls) still
    settles its turn rather than showing "The response was interrupted"."""
    from row_bot import threads
    from row_bot.runtime.checkpoint_reader import BlobReader
    from tests.contracts.client_platform.test_headless_lifecycle import submit
    from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream

    history = []
    for index in range(150):
        call = f"call-{index}"
        history += [AIMessage(content="", id=f"step-{index}",
                              tool_calls=[{"id": call, "name": "browser_click", "args": {"control": "Next"}}]),
                    ToolMessage(content="Clicked", tool_call_id=call, id=f"result-{index}")]
    assert threads.append_checkpoint_messages("conversation-a", history)
    monkeypatch.setattr(BlobReader, "MAX_NODES", 2000)  # The flat budget, scaled to this chat's size.
    fake = ScriptedAgentStream((("token", "All done"),
        CheckpointCommit((AIMessage(content="All done", id="long-chat-reply"),), "long-chat-reply"),
        ("done", "All done")))
    handle = platform.registry.get(submit(platform, fake, "long-chat")["execution_id"])

    assert handle.producer_done.wait(10)
    assert handle.status == "completed"
    assert platform.snapshot("conversation-a")["rows"][-1]["id"] == "assistant:checkpoint:long-chat-reply"


def test_multimodal_native_content_never_adopts_by_matching_only_text(platform):
    from tests.contracts.client_platform.test_headless_lifecycle import submit
    from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream
    content = [{"type": "text", "text": "Same text"},
               {"type": "image_url", "image_url": {"url": "data:image/png;base64,Zml4dHVyZQ=="}}]
    fake = ScriptedAgentStream((("token", "Same text"),
        CheckpointCommit((AIMessage(content=content, id="multimodal-native"),), "multimodal-native"), ("done", "Same text")))
    accepted = submit(platform, fake, "multimodal")
    assert platform.registry.get(accepted["execution_id"]).producer_done.wait(10)
    settled = [event for event in platform.events_since("conversation-a", "0")["events"]
               if event["type"] == "transcript.settled"]
    assert settled[-1]["payload"]["adoption"] == "no_adoption"
