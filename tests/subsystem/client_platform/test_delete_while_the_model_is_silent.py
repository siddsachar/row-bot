"""Deleting a chat whose model has the message and says nothing yet, with the app's own agent and HTTP client (U194)."""
from __future__ import annotations

import time

import pytest

from tests.contracts.client_platform.test_headless_lifecycle import command, platform as platform
from tests.helpers.client_platform_fakes import fixture_id
from tests.subsystem.providers.test_first_message_and_model_check import FIRST, server as server

pytestmark = pytest.mark.slow


def test_a_chat_waiting_for_a_silent_server_is_stopped_and_deleted_within_the_wait(platform, server, monkeypatch):  # noqa: F811
    from row_bot import thread_cleanup, threads
    from row_bot.application import conversation_deletion
    from row_bot.providers import custom

    monkeypatch.setattr(thread_cleanup, "_start_purge_timer", lambda _delay: None)
    assert custom.check_before_first_use(FIRST) is True
    server.go.clear()
    server.asked.clear()
    sent = platform.execute(owner_id="fixture-owner", idempotency_key=fixture_id("silent:key"), target="conversation-a",
                            command=command("conversation.submit", "silent", {
                                "submission_id": fixture_id("silent"), "text": "Are you there?", "attachment_refs": [],
                                "model_selection": {"provider_id": "custom_openai_found", "model_ref": FIRST}}))
    handle = platform.registry.get(sent["execution_id"])
    assert server.asked.wait(30), handle.status
    revision = platform.get_conversation("conversation-a")["revision"]
    began = time.monotonic()
    deleted = platform.execute(owner_id="fixture-owner", idempotency_key=fixture_id("delete:key"), target="conversation-a",
                               command=command("conversation.delete", "delete", {"undo": True}, revision=revision))
    took = time.monotonic() - began
    print(f"stopped and deleted in {took:.2f} s")
    assert deleted["status"] == "DeleteCompleted"
    assert took < conversation_deletion.STOP_SECONDS / 2
    assert handle.producer_done.is_set() and handle.status == "stopped"
    platform.execute(owner_id="fixture-owner", idempotency_key=fixture_id("restore:key"), target="conversation-a",
                     command=command("conversation.restore", "restore"))
    assert "Are you there?" in [str(message.content) for message in threads.get_latest_checkpoint_messages("conversation-a")]
