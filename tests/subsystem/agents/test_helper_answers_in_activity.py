"""Settings › Activity tells the person's real answer to a helper's card, on one line per question (U175).

A helper's no stops it, so its call never runs again to finish its line; its yes finished a second line beside the
one that waited. Both kept saying "Waiting for you" for good. A card that still waits must keep saying so. Safety
tests (what the person approved or refused): they stay in the pull request lane.
"""

from __future__ import annotations

import json

import pytest

from row_bot import activity_log, questions
from row_bot.application import client_activity

pytestmark = pytest.mark.subsystem

PARENT = "parent-chat"
QUESTION = {"__interrupt_id": "q1", "kind": "question", "tool": questions.QUESTION_TOOL, "questions": [
    {"question": "How many beds?", "header": "Beds", "options": [{"label": "Two"}, {"label": "Three"}]}]}
_ASKING = {"stage": "asking", "level": "approve", "tool": "run_command", "label": "Run a command",
           "description": "Run shell command: Remove-Item mine.txt"}


def _decided(outcome: str) -> dict:
    return {**_ASKING, "stage": "decided", "outcome": outcome, "by": "person"}


@pytest.fixture
def helpers(tmp_path, monkeypatch, reload_for_data_dir):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data))
    modules = reload_for_data_dir(data, "row_bot.threads", "row_bot.tasks", "row_bot.agent_runs",
                                  "row_bot.agent_runner")
    monkeypatch.setattr(activity_log, "_waiting", None)
    yield Helpers(*modules[1:])
    activity_log.flush()


class Helpers:
    def __init__(self, tasks, agent_runs, agent_runner) -> None:
        self.tasks, self.runs, self.runner = tasks, agent_runs, agent_runner

    def start(self, name: str) -> dict:
        return self.runs.create_agent_run(kind="subagent", parent_thread_id=PARENT, thread_id=f"{name}-thread",
                                          status="running", display_name=name)

    def call(self, run: dict, *decisions: dict, paused: bool = False, call_id: str = "call_0") -> None:
        activity_log.record(activity_log.ToolCall(
            call_id=call_id, tool="run_command", thread_id=run["thread_id"], surface="agent_child",
            agent_run_id=run["id"], decisions=decisions, paused=paused))
        assert activity_log.flush()

    def ask(self, run: dict, **kwargs) -> str:
        """The helper pauses on a card: its line, and its approval request."""
        self.call(run, _ASKING, paused=True, **kwargs)
        token, approval_id = self.tasks.create_approval_request(
            run["id"], "", "agent_interrupt", "Run a command", agent_run_id=run["id"], resume_kind="agent_run",
            source_thread_id=run["thread_id"], parent_thread_id=PARENT)
        self.runs.save_agent_resume_state(run["id"], {"resume_token": token, "approval_id": approval_id},
                                          status="waiting_approval")
        return token

    def answered(self, token: str, status: str) -> None:
        """The request's own record, as an earlier version left it."""
        with self.tasks._get_conn() as conn:
            conn.execute("UPDATE approval_requests SET status = ? WHERE resume_token = ?", (status, token))


def _lines(**filters) -> list[tuple[str, bool]]:
    return [(item["outcome"], item["pending"]) for item in client_activity.read_activity(**filters)["items"]]


def test_a_denied_helper_card_says_you_said_no(helpers):
    run = helpers.start("deleter")
    token = helpers.ask(run)
    assert _lines() == [("asked", True)]

    assert helpers.tasks.respond_to_approval(token, False, source="app")

    assert helpers.runs.get_agent_run(run["id"])["status"] == "stopped"
    # What was refused to a helper is listed under "You said no" too, from the first read.
    assert _lines(outcome="denied") == [("denied", False)]
    assert _lines() == [("denied", False)]
    assert client_activity.read_summary(since=0)["denied"] == 1
    [item] = client_activity.read_activity()["items"]
    assert (item["decided_by"], item["summary"]) == ("person", _ASKING["description"])


def test_todays_count_and_the_export_have_the_answer_without_the_page_read_first(helpers):
    helpers.tasks.respond_to_approval(helpers.ask(helpers.start("one")), False, source="app")
    assert client_activity.read_summary(since=0)["denied"] == 1

    helpers.tasks.respond_to_approval(helpers.ask(helpers.start("two")), False, source="app")
    assert client_activity.export_csv().decode("utf-8").count("You said no") == 2


def test_an_approved_helper_card_is_one_line_with_the_yes(helpers):
    run = helpers.start("deleter")
    helpers.ask(run)
    helpers.call(run, _ASKING, _decided("allow"))

    assert _lines() == [("approved_by_you", False)]


def test_two_helpers_that_count_their_calls_alike_keep_their_own_lines(helpers):
    first, second = helpers.start("first"), helpers.start("second")
    helpers.ask(first)
    helpers.ask(second)
    # The chat's own call of the same id is another one as well.
    activity_log.record(activity_log.ToolCall(call_id="call_0", tool="read_notes", thread_id=PARENT))
    helpers.call(second, _ASKING, _decided("allow"))

    by_run = {item["source_id"]: (item["outcome"], item["pending"])
              for item in client_activity.read_activity()["items"]}
    assert by_run == {"": ("ran", False), first["id"]: ("asked", True), second["id"]: ("approved_by_you", False)}


def test_a_card_that_still_waits_keeps_saying_so(helpers):
    run = helpers.start("deleter")
    helpers.ask(run)
    activity_log.settle_pending(PARENT)  # The chat's own turn ended meanwhile.
    assert activity_log.flush()
    assert _lines() == [("asked", True)]

    # Between a yes and the next card's request, the helper is at work: nothing is said for the person.
    helpers.answered(helpers.ask(helpers.start("other")), "approved")
    with helpers.tasks._get_conn() as conn:
        conn.execute("UPDATE agent_runs SET status = 'running' WHERE thread_id = 'other-thread'")
    assert _lines() == [("asked", True), ("asked", True)]


@pytest.mark.parametrize(("request_says", "line"), [
    ("denied", "denied"), ("approved", "approved_by_you"),
    # Nobody answered these: "Not answered", never a no of the person's.
    ("cancelled", "asked"), ("timed_out", "asked"),
])
def test_a_line_an_earlier_version_left_waiting_says_what_became_of_it(helpers, request_says, line):
    run = helpers.start("deleter")
    helpers.answered(helpers.ask(run), request_says)
    helpers.runs.finish_agent_run(run["id"], "stopped")

    assert _lines() == [(line, False)]


def test_the_second_line_an_earlier_version_left_beside_a_yes_goes(helpers):
    run = helpers.start("deleter")
    helpers.ask(run)
    # As 5.6's release candidates wrote the yes: under the helper's thread, beside the line that waited.
    activity_log.record(activity_log.ToolCall(
        call_id=f"{run['thread_id']}:call_0", tool="run_command", thread_id=run["thread_id"], surface="agent_child",
        agent_run_id=run["id"], decisions=(_ASKING, _decided("allow"))))
    assert activity_log.flush()

    assert _lines() == [("approved_by_you", False)]


def test_a_helper_stopped_while_its_card_waited_was_not_answered(helpers):
    run = helpers.start("deleter")
    helpers.answered(helpers.ask(run), "cancelled")
    helpers.runs.finish_agent_run(run["id"], "stopped", status_message="Stopped")

    assert _lines(outcome="denied") == []
    assert "Not answered" in client_activity.export_csv().decode("utf-8")


def test_a_skipped_question_is_never_a_no_to_the_action_beside_it(helpers):
    run = helpers.start("asker")
    token = helpers.ask(run)
    with helpers.tasks._get_conn() as conn:
        conn.execute("UPDATE approval_requests SET approval_payload_json = ? WHERE resume_token = ?",
                     (json.dumps({"interrupts": [QUESTION]}), token))
        [payload] = conn.execute("SELECT approval_payload_json FROM approval_requests").fetchone()
    assert questions.stored_question(payload) is not None
    helpers.answered(token, "denied")
    helpers.runs.finish_agent_run(run["id"], "failed")

    assert _lines() == [("asked", False)]
