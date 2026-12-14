"""An approval answered while the turn that asked is still ending goes on once it has ended.

The card shows as soon as the run asks, while its run is still ending (saving, settling); until the run has
stopped to wait, the platform's one-run-at-a-time rule refused the answer (generation_active). A tap on Approve
in that window did nothing, and a spoken yes was dropped (13 Dec).
"""
# ruff: noqa: F811 -- shared fixture
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from tests.contracts.client_platform.test_headless_lifecycle import command, platform, submit  # noqa: F401
from tests.helpers.client_platform_fakes import ScriptedAgentStream

pytestmark = pytest.mark.subsystem

APPROVAL = {"__interrupt_id": "synthetic-interrupt", "tool": "fixture_tool", "description": "Synthetic approval"}


def test_an_approval_answered_while_its_turn_is_still_ending_resumes_once_it_has_ended(platform, request):
    fake = ScriptedAgentStream(
        (("interrupt", APPROVAL),),
        (("tool_done", {"name": "fixture_tool", "tool_call_id": "call-1", "content": "Done."}),
         ("token", "All done"),
         ("done", "All done")))
    asked, ended, resumed = threading.Event(), threading.Event(), threading.Event()
    request.addfinalizer(ended.set)  # A failure never leaves the run paused.

    def stream(*args, **kwargs):
        yield from fake.stream(*args, **kwargs)
        asked.set()  # The card is out; the run is still ending.
        assert ended.wait(10)

    def resume(*args, **kwargs):
        yield from fake.resume(*args, **kwargs)
        resumed.set()

    # The wrappers are the run's factories from the start: swapped in after submit, a run that read its factory
    # first ran the bare script and never paused (CI, 13 Dec).
    accepted = submit(platform, SimpleNamespace(stream=stream, resume=resume), "ending")
    first = platform.registry.get(accepted["execution_id"])
    assert asked.wait(10)
    assert not first.producer_done.is_set()

    receipt = platform.execute(owner_id="owner", idempotency_key="approve-early", target=first.approval_id,
                               command=command("approval.resolve", "approve-early", {"decision": "approve"}))
    assert receipt["status"] == "accepted"
    assert not resumed.is_set()  # It waits for the turn to end; never a second run beside it.

    ended.set()
    assert resumed.wait(10)
    assert first.status == "waiting_approval"
    assert fake.calls[-1]["approved"] is True
    assert platform.get_approval(first.approval_id)["status"] == "approved"


def test_a_chat_app_s_approve_in_that_window_goes_on_the_same_way(platform, monkeypatch, request):
    from row_bot import tasks
    from row_bot.application import client_platform
    monkeypatch.setattr(client_platform, "client_platform_service", platform)  # One service, as in the app.
    fake = ScriptedAgentStream(
        (("interrupt", APPROVAL),),
        (("token", "All done"), ("done", "All done")))
    asked, ended, resumed = threading.Event(), threading.Event(), threading.Event()
    request.addfinalizer(ended.set)  # A failure never leaves the run paused.

    def stream(*args, **kwargs):
        yield from fake.stream(*args, **kwargs)
        asked.set()
        assert ended.wait(10)

    def resume(*args, **kwargs):
        yield from fake.resume(*args, **kwargs)
        resumed.set()

    # The wrappers are the run's factories from the start: swapped in after submit, a run that read its factory
    # first ran the bare script and never paused (CI, 13 Dec).
    accepted = submit(platform, SimpleNamespace(stream=stream, resume=resume), "ending-channel")
    first = platform.registry.get(accepted["execution_id"])
    assert asked.wait(10)
    with tasks._get_conn() as conn:
        token = conn.execute("SELECT resume_token FROM approval_requests WHERE id=?",
                             (first.approval_id,)).fetchone()["resume_token"]

    # Telegram's (or Slack's) Approve, tapped while the run that asked is still ending.
    assert tasks.respond_to_approval(token, True, source="telegram") is True

    ended.set()
    assert resumed.wait(10)
    assert fake.calls[-1]["approved"] is True
    assert platform.get_approval(first.approval_id)["status"] == "approved"
