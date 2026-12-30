"""A tool step and its media are first shown in the row they stay in.

The message that calls a tool is saved before the tool runs, but it reached the chat only on a later read: the
step and its pictures were drawn in the live answer, then drawn anew in their saved row (a video loaded again,
media.spec.ts under load). The step's saved row is now read in before the step is published, only while the
chat lacks it, and a read that fails never holds the turn up.
"""
from __future__ import annotations

import logging
import threading

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
import pytest

from tests.contracts.client_platform.test_headless_lifecycle import platform, submit
from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream, fixture_id

# ruff: noqa: F401, F811 -- the imported pytest fixture is requested by name.

pytestmark = pytest.mark.subsystem

CHAT = "conversation-a"


def _turn(platform, *, saved_before_call: bool = True):
    """Narration, a tool step whose calling message is saved (before its call, as LangGraph saves it, or only
    with its result), its result, and the answer."""
    call, result, answer = fixture_id("call"), fixture_id("result"), fixture_id("answer")
    calling = CheckpointCommit((AIMessage(id=fixture_id("calling"), content="",
                                          tool_calls=[{"id": call, "name": "fixture_image", "args": {}}]),))
    steps = [("token", "Looking."),
             *([calling] if saved_before_call else []),
             ("tool_call", {"tool_call_id": call, "message_id": result, "name": "fixture_image"}),
             *([] if saved_before_call else [calling]),
             CheckpointCommit((ToolMessage(id=result, tool_call_id=call, content="Made it."),)),
             ("tool_done", {"tool_call_id": call, "message_id": result, "name": "fixture_image"}),
             ("token", " Done."),
             CheckpointCommit((AIMessage(id=answer, content="Looking. Done."),), answer),
             ("done", "Looking. Done.")]
    return call, ScriptedAgentStream(tuple(steps))


def _watch(platform, monkeypatch, call: str, *, fail: bool = False,
           free: list[bool] | None = None) -> tuple[list[tuple[str, bool]], list[int]]:
    """Each step event, with whether its saved row was in the chat as it was published; and the reads a step
    made before it was shown (failing them, with *fail*)."""
    published: list[tuple[str, bool]] = []
    reads: list[int] = []
    projection, publish = platform.projection, platform.projection.publish
    read_tail = platform._read_tail

    def watched(conversation_id, event_type, payload, **kwargs):
        if event_type == "tool.activity":
            published.append((payload["state"], projection.holds_tool_call(conversation_id, call)))
        return publish(conversation_id, event_type, payload, **kwargs)

    from row_bot.application import client_platform

    decode, inside = client_platform.project_checkpoint_records, []

    def probed(*args, **kwargs):
        if inside and free is not None:  # Could another chat's command go ahead while the tail is decoded?
            def other_chat() -> None:
                if client_platform._COMMAND_LOCK.acquire(timeout=5):
                    client_platform._COMMAND_LOCK.release()
                    free.append(True)
                else:
                    free.append(False)

            worker = threading.Thread(target=other_chat)
            worker.start()
            worker.join(10)
        return decode(*args, **kwargs)

    def counted(conversation_id):
        reads.append(1)
        if fail:
            raise OSError("checkpoint unreadable")
        inside.append(1)
        try:
            return read_tail(conversation_id)
        finally:
            inside.pop()

    monkeypatch.setattr(client_platform, "project_checkpoint_records", probed)
    monkeypatch.setattr(projection, "publish", watched)
    monkeypatch.setattr(platform, "_read_tail", counted)
    return published, reads


def _run(platform, fake) -> None:
    handle = platform.registry.get(submit(platform, fake)["execution_id"])
    assert handle.producer_done.wait(10)
    assert handle.status == "completed", handle.status


def test_a_step_is_shown_only_once_its_saved_row_is_in_the_chat(platform, monkeypatch):
    call, fake = _turn(platform)
    published, _reads = _watch(platform, monkeypatch, call)

    _run(platform, fake)

    assert published == [("tool_call", True), ("tool_done", True)]


def test_a_step_read_never_holds_up_another_chats_commands(platform, monkeypatch):
    # A read in a long chat takes tens of milliseconds; every chat's commands share one lock.
    call, fake = _turn(platform, saved_before_call=False)
    free: list[bool] = []
    _published, reads = _watch(platform, monkeypatch, call, free=free)

    _run(platform, fake)

    assert reads and free and all(free)


def test_a_step_saved_only_with_its_result_is_read_in_before_the_result(platform, monkeypatch):
    # The call can come before its message's save is written: the result's read brings it in.
    call, fake = _turn(platform, saved_before_call=False)
    published, _reads = _watch(platform, monkeypatch, call)

    _run(platform, fake)

    assert published == [("tool_call", False), ("tool_done", True)]


def test_a_step_already_in_the_chat_costs_no_read(platform, monkeypatch):
    call, fake = _turn(platform)
    published, reads = _watch(platform, monkeypatch, call)
    monkeypatch.setattr(platform.projection, "holds_tool_call", lambda conversation_id, call_id: True)

    _run(platform, fake)

    assert [state for state, _ in published] == ["tool_call", "tool_done"]
    assert reads == []


def test_a_step_whose_row_never_comes_is_read_for_at_most_once_per_event(platform, monkeypatch):
    call, fake = _turn(platform)
    published, reads = _watch(platform, monkeypatch, call)
    monkeypatch.setattr(platform.projection, "holds_tool_call", lambda conversation_id, call_id: False)

    _run(platform, fake)

    # Its call and its result read once each, never more.
    assert len(reads) == 2
    assert [state for state, _ in published] == ["tool_call", "tool_done"]


def test_a_failed_read_never_holds_the_turn_up_and_is_logged(platform, monkeypatch, caplog):
    call, fake = _turn(platform)
    published, reads = _watch(platform, monkeypatch, call, fail=True)

    with caplog.at_level(logging.WARNING, logger="row_bot.application.client_platform"):
        _run(platform, fake)

    assert reads and [state for state, _ in published] == ["tool_call", "tool_done"]
    assert "Couldn't read a step's saved row in" in caplog.text


def _held_step_read(platform, monkeypatch, call: str):
    """A step read on its own thread, held after it has read the saved tail and before it puts it in."""
    from types import SimpleNamespace

    read, held, go = platform._read_tail, threading.Event(), threading.Event()

    def holding(conversation_id):
        result = read(conversation_id)
        held.set()
        assert go.wait(10)
        return result

    monkeypatch.setattr(platform, "_read_tail", holding)
    worker = threading.Thread(target=platform._read_in_step, args=(CHAT, SimpleNamespace(), call, "tool_call"))
    worker.start()
    assert held.wait(10)
    return worker, go


def _saved_step(call: str, index: int) -> list:
    return [AIMessage(id=fixture_id(f"calling-{index}"), content="",
                      tool_calls=[{"id": call, "name": "fixture_image", "args": {}}]),
            ToolMessage(id=fixture_id(f"result-{index}"), tool_call_id=call, content="Made it.")]


def _rows(platform) -> list[dict]:
    rows = platform.projection.snapshot(CHAT)["rows"]
    assert len({row["id"] for row in rows}) == len(rows)  # No row twice.
    return rows


def test_a_step_read_and_an_open_chat_at_once_leave_the_chat_as_one_read_would(platform, monkeypatch):
    from row_bot.threads import append_checkpoint_messages

    call = fixture_id("call")
    assert append_checkpoint_messages(CHAT, [HumanMessage(id=fixture_id("asked"), content="Draw it."),
                                             *_saved_step(call, 1)])
    worker, go = _held_step_read(platform, monkeypatch, call)

    platform.snapshot(CHAT)  # The chat opened elsewhere reads the same save in meanwhile.
    opened = _rows(platform)
    go.set()
    worker.join(10)

    assert _rows(platform) == opened
    platform._refresh_checkpoint(CHAT, reread=True)
    assert _rows(platform) == opened  # What one read of that save shows.
    assert platform.projection.holds_tool_call(CHAT, call)


def test_a_step_read_never_puts_an_older_save_over_a_newer_one(platform, monkeypatch):
    from row_bot.threads import append_checkpoint_messages, get_latest_checkpoint_revision

    first, second = fixture_id("call-1"), fixture_id("call-2")
    assert append_checkpoint_messages(CHAT, [HumanMessage(id=fixture_id("asked"), content="Draw it."),
                                             *_saved_step(first, 1)])
    worker, go = _held_step_read(platform, monkeypatch, first)

    assert append_checkpoint_messages(CHAT, _saved_step(second, 2))  # Saved, and read in, meanwhile.
    platform.snapshot(CHAT)
    newer = _rows(platform)
    go.set()
    worker.join(10)

    assert platform.projection.snapshot(CHAT)["checkpoint_revision"] == get_latest_checkpoint_revision(CHAT)
    assert _rows(platform) == newer
    assert platform.projection.holds_tool_call(CHAT, first) and platform.projection.holds_tool_call(CHAT, second)
