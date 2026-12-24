"""Say to run for workflows (5.6): a phrase starts a run as Run now does and never skips a card.

Security-sensitive, so it stays in the pull request lane: a phrase-started run on Ask still stops at its
card, a spoken yes answers that card through the card's own command, only the person's editor sets a
phrase, and a phrase Talk already listens for is refused. Real admission, run and approval owners with a
scripted model; nothing is posted, sent or spoken.
"""
from __future__ import annotations

import sqlite3
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from tests.contracts.client_platform.test_headless_lifecycle import platform  # noqa: F401
from tests.subsystem.voice.test_client_voice_admission import setup
from tests.subsystem.voice.test_voice_approvals import MOVE
from tests.subsystem.workflows.test_workflow_runs_as_chat import (  # noqa: F401
    Recording, latest, pending_approval, reply, settle, workflows,
)

pytestmark = pytest.mark.subsystem


class Levels(Recording):
    """Keeps the approval level each turn ran at: the level that decides which actions wait on a card."""

    def __init__(self, *scripts) -> None:
        super().__init__(*scripts)
        self.levels: list[str] = []

    def stream(self, text, enabled_tools, config, *, stop_event=None):
        self.levels.append(str(config["configurable"].get("approval_mode") or ""))
        yield from super().stream(text, enabled_tools, config, stop_event=stop_event)


def _fields(name: str = "Morning brief", said: tuple[str, ...] = ("morning brief",)):
    from row_bot.application.task_controls import TaskEditableFields

    return TaskEditableFields(name=name, description="", icon="⚡", prompts=("Tidy my notes.",), enabled=False,
                              schedule=None, at=None, notify_only=False, notify_label="", channels=(),
                              say_to_run=said)


def _saved(tasks, level: str = "approve", **fields) -> dict:
    """A workflow saved through the person's editor, at an approval level, on the scripted model."""
    from row_bot import threads
    from row_bot.application.task_controls import create_saved_task

    task_id = create_saved_task(_fields(**fields), stable_task_id=uuid4().hex[:12], validate=lambda: None).task.id
    tasks.update_task(task_id, safety_mode=level)
    thread_id = tasks._prepare_task_thread(tasks.get_task(task_id))
    with sqlite3.connect(threads.DB_PATH) as connection:
        connection.execute("UPDATE thread_meta SET model_override='fixture/model' WHERE thread_id=?", (thread_id,))
    return tasks.get_task(task_id)


class _Session:
    """What Talk hears of the workflow run: only its card, through ``workflow_event``."""

    closed = False

    def __init__(self) -> None:
        self.events: list[tuple[str, str, object]] = []

    def workflow_event(self, name: str, kind: str, payload: object) -> None:
        self.events.append((name, kind, payload))


def _talk(platform):  # noqa: F811
    """A Talk session's host on a voice chat of its own (the real host, over a stand-in lease)."""
    from row_bot.voice.client_duplex import ConversationVoiceHost

    adapter, owner, lease = setup(platform)
    lease.last_activity = 0.0
    transport = SimpleNamespace(_admission=adapter, coordinator=platform.dictation.coordinator,
                                _lease=lambda _owner, _handle: lease, _listeners=platform.voice_listeners,
                                _clock=time.monotonic)
    host = ConversationVoiceHost(transport, owner, SimpleNamespace(), lambda: None)
    host.session = _Session()
    return host, owner


def _wait_for(check, seconds: float = 5.0):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "timed out"
        threading.Event().wait(0.02)


def test_a_phrase_started_ask_run_stops_at_its_card_and_a_spoken_yes_answers_it(workflows, platform):  # noqa: F811
    answers: list[bool] = []
    fake = Levels((("interrupt", [{"__interrupt_id": "card-1", **MOVE}]),), reply("Moved."))

    def resume(enabled, config, approved, **options):
        answers.append(approved)
        yield from fake.resume(enabled, config, approved, **options)

    platform.stream_factory, platform.resume_factory = fake.stream, resume
    task = _saved(workflows, "approve")
    host, owner = _talk(platform)

    outcome = host.run_phrase("Hey Row-Bot, morning brief please", str(uuid4()))
    assert (outcome.kind, outcome.speakable) == ("phrase", "Starting Morning brief.")
    thread_id = task["persistent_thread_id"]
    settle(platform, thread_id)
    waiting = latest(workflows, task["id"])
    # As Run now: its own chat at its own level, and nothing ran before the person's answer.
    assert waiting["status"] == "waiting" and waiting["thread_id"] == thread_id != owner.conversation_id
    assert fake.levels == ["approve"]
    assert answers == []
    approval_id = pending_approval(workflows, thread_id)
    notes = [row["blocks"][0]["text"] for row in platform.snapshot(thread_id)["rows"]
             if row.get("note") == "continuation"]
    assert notes and notes[-1].startswith("Said in Talk · ")

    # Talk heard its card, once, as the voice notice it says.
    cards = [payload for _name, kind, payload in host.session.events if kind == "interrupt"]
    assert [card["approval_id"] for card in cards] == [approval_id] and cards[0]["voice"] is True
    assert {name for name, _kind, _payload in host.session.events} == {"Morning brief"}

    assert host.answer_approval(approval_id, True, str(uuid4())) == "answered"
    _wait_for(lambda: answers == [True])
    settle(platform, thread_id)
    assert latest(workflows, task["id"])["status"] == "completed"
    host.close()
    assert thread_id not in platform.voice_listeners


def test_a_card_of_a_chat_the_phrase_did_not_start_is_not_answered_by_voice(workflows, platform):  # noqa: F811
    fake = Recording((("interrupt", [{"__interrupt_id": "card-1", **MOVE}]),), reply("Moved."))
    platform.stream_factory, platform.resume_factory = fake.stream, fake.resume
    task = _saved(workflows, "approve")
    tasks = workflows
    from row_bot.tools import registry as tool_registry
    tasks.run_task_background(task["id"], task["persistent_thread_id"],
                              [tool.name for tool in tool_registry.get_enabled_tools()], trigger="Run now")
    settle(platform, task["persistent_thread_id"])
    approval_id = pending_approval(tasks, task["persistent_thread_id"])
    host, _owner = _talk(platform)
    assert host.answer_approval(approval_id, True, str(uuid4())) == "gone"
    assert platform.get_approval(approval_id)["status"] == "pending"


def test_a_phrase_does_not_stack_a_second_run(workflows, platform):  # noqa: F811
    from tests.helpers.client_platform_fakes import StreamBarrier
    barrier = StreamBarrier()
    fake = Levels((barrier, ("done", None)))
    platform.stream_factory, platform.resume_factory = fake.stream, fake.resume
    task = _saved(workflows, "full")
    host, _owner = _talk(platform)
    try:
        assert host.run_phrase("morning brief", str(uuid4())).speakable == "Starting Morning brief."
        assert barrier.entered.wait(5)
        again = host.run_phrase("Morning briefs.", str(uuid4()))  # A plural on the last word is the phrase.
        assert (again.kind, again.speakable) == ("phrase", "Morning brief is already running.")
        assert len(workflows.get_run_history(task["id"], limit=5)) == 1
        assert fake.levels == ["full"]  # Hands-off stays Hands-off: the phrase changes no level.
    finally:
        barrier.release.set()
        settle(platform, task["persistent_thread_id"])
        host.close()


def test_words_that_are_no_phrase_go_on_to_the_chat(workflows, platform):  # noqa: F811
    _saved(workflows, "approve")
    host, _owner = _talk(platform)
    assert host.run_phrase("Can you run morning brief later?", str(uuid4())) is None
    assert host.run_phrase("Morning", str(uuid4())) is None
    assert host.run_phrase("Morning breeze", str(uuid4())) is None  # A near miss is the person's words.


@pytest.mark.parametrize("said, code", [
    ("End voice", "say_to_run_end_voice"),
    ("End voices", "say_to_run_end_voice"),  # Matched with a plural, so kept for End voice too.
    ("Go ahead", "say_to_run_answer"),
    ("Stop", "say_to_run_run_control"),
    ("Hey Row-Bot", "say_to_run_filler"),
    ("Daily digest", "say_to_run_taken"),
    ("Daily digests", "say_to_run_taken"),
])
def test_a_clashing_phrase_is_refused_with_a_plain_reason_and_nothing_saved(workflows, platform, said, code):  # noqa: F811,E501
    from row_bot.application.task_controls import TaskControlError, get_task_editor, update_saved_task

    _saved(workflows, name="Daily digest", said=("daily digest",))
    task = _saved(workflows)
    before = get_task_editor(task["id"])
    with pytest.raises(TaskControlError) as refused:
        update_saved_task(task["id"], _fields(said=(said,)), expected_revision=before.revision, validate=lambda: None)
    assert refused.value.code == code
    after = get_task_editor(task["id"])
    assert after.revision == before.revision and after.fields.say_to_run == ("morning brief",)


def test_the_editor_saves_a_tidied_phrase_and_a_copy_starts_without_one(workflows, platform):  # noqa: F811
    from row_bot.application.task_controls import get_task_editor, update_saved_task

    task = _saved(workflows)
    before = get_task_editor(task["id"])
    saved = update_saved_task(task["id"], _fields(said=("  Morning   brief ", "daily brief")),
                              expected_revision=before.revision, validate=lambda: None)
    assert saved.task.fields.say_to_run == ("Morning brief", "daily brief")
    copy = workflows.duplicate_task(task["id"])
    assert workflows.get_task(copy)["say_to_run"] == []


def test_the_models_tools_cannot_set_a_phrase(workflows, platform, monkeypatch):  # noqa: F811
    from row_bot.tools import task_tool

    monkeypatch.setattr(task_tool, "tasks_db", workflows)
    tools = {tool.name: tool for tool in task_tool.TaskTool().as_langchain_tools()}
    task = _saved(workflows)
    try:
        tools["task_update"].invoke({"task_id": task["id"], "say_to_run": ["yes"], "description": "Daily."})
    except Exception:
        pass  # Refused outright is as good as ignored.
    created = tools["task_create"].invoke({"name": "Tea", "delay_minutes": 20, "say_to_run": ["tea time"]})
    assert workflows.get_task(task["id"])["say_to_run"] == ["morning brief"]
    assert all(item["say_to_run"] == [] for item in workflows.list_tasks() if item["id"] != task["id"])
    assert "say_to_run" not in created.lower()
