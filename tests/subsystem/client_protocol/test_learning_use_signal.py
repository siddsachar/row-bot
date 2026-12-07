"""What a client does that counts as the person using Row-Bot for Learning's lease (L-3).

Training pauses at its next step when the person used Row-Bot in the last few minutes. Opening or reloading
the app restores its conversation through the same read a switch makes, so every page load paused training
(``pause_reason: in_use``, with no chat). Reads never count now; typing in a chat and sending do.
"""
from __future__ import annotations

import pytest

from tests.subsystem.client_protocol.test_protocol_application import _client, service
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

# ruff: noqa: F401, F811 -- the imported pytest fixture is requested by name.

pytestmark = pytest.mark.subsystem


@pytest.fixture
def clock(service, tmp_path, monkeypatch):
    """Memory extraction's activity clock (the lease's probe), an hour after the person last did anything."""
    from row_bot import memory_extraction, threads

    drafts = tmp_path / "thread-ui"
    drafts.mkdir()
    monkeypatch.setattr(threads, "_THREAD_UI_DIR", drafts)
    now = {"value": 10_000.0}
    monkeypatch.setattr(memory_extraction.time, "monotonic", lambda: now["value"])
    monkeypatch.setattr(memory_extraction, "_last_activity_ts", now["value"] - 3600)
    return now


def _lease():
    """The lease with its real activity probe and nothing else running."""
    from row_bot.learning.lease import ResourceLease

    return ResourceLease(generations=lambda: (), workflows=lambda: False, indexing=lambda: False,
                         dreaming=lambda: False, extracting=lambda: False).read()


def test_opening_or_reloading_a_conversation_is_not_use_and_typing_in_it_is(service, clock):
    from row_bot import threads

    service.readiness_factory = lambda _: False
    first = threads.create_thread("Restored on load", seed_default_skills=False)
    second = threads.create_thread("Switched to", seed_default_skills=False)
    with _client(service) as client:
        _, headers = bootstrap(client)
        for conversation in (first, first, second, first):  # a load, a reload, a switch and back
            response = client.get(f"/api/v1/conversations/{conversation}/open", headers=headers)
            assert response.status_code == 200, response.text
        state = _lease()
        assert state.since_activity == 3600 and not state.recently_used and state.free

        clock["value"] += 30
        draft = client.get(f"/api/v1/conversations/{first}/draft", headers=headers).json()
        saved = client.put(f"/api/v1/conversations/{first}/draft", headers=headers,
                           json={"expected_revision": draft["revision"], "text": "Can you", "attachment_refs": []})
        assert saved.status_code == 200, saved.text
        state = _lease()
    assert state.since_activity == 0 and state.recently_used and not state.free
