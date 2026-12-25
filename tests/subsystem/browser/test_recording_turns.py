"""A recording Row-Bot starts ends with its turn (5.6).

A turn's browser recording ran on an idle page for 20 hours after the turn failed (a provider signed out
14 seconds after it started): nothing stopped it. Now one Row-Bot started stops, and its video is saved,
when the turn that started it ends without stopping it, however it ends: its answer, an error, a Stop or
a cut-off. A turn that pauses for the person keeps it until the turn goes on and ends. A recording the
person started carries on.

Real Agent turns on the real graph (``agent.stream_agent`` and ``agent.invoke_agent``); the model is
scripted and the capture is a fake that "writes" a tiny MP4 when asked to stop.
"""

from __future__ import annotations

import errno
import sqlite3
import threading
from pathlib import Path

import pytest
from langchain_core.tools import tool

from row_bot import recordings
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

# What `row-bot run` waits for, and Ctrl+C during it, differ by OS.
pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

_MP4 = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 64


class _Capture:
    """Writes its 'video' when asked to stop, as a backend finalizes its file."""

    def __init__(self, record: recordings.Recording, path: Path) -> None:
        self.record, self.path = record, path
        self.stopped: list[str] = []

    def request_stop(self, reason: str) -> None:
        self.stopped.append(reason)
        self.path.write_bytes(_MP4)
        recordings.finished(self.record, reason, self.path)


captures: list[_Capture] = []


def _begin(record: recordings.Recording, path: Path) -> _Capture:
    captures.append(_Capture(record, path))
    return captures[-1]


@tool
def record_page() -> str:
    """Record this chat's page (as browser_record starts one: Row-Bot's, in this turn)."""
    from row_bot.agent import get_active_runtime_context

    record = recordings.start(get_active_runtime_context()["thread_id"], "browser", max_minutes=None, begin=_begin)
    return recordings.summary(record)


@tool
def stop_recording() -> str:
    """Stop this chat's recording."""
    from row_bot.agent import get_active_runtime_context

    record = recordings.active_for(get_active_runtime_context()["thread_id"], "browser")
    recordings.stop(record.recording_id, by="agent")
    return recordings.summary(record)


@tool
def delete_file(path: str) -> str:
    """Delete one of the person's files (asks first)."""
    from row_bot.tools import approval_gate

    refusal = approval_gate.gate_action({"tool": "delete_file", "label": "Delete a file",
                                         "description": f"Delete {path}"})
    return refusal or f"Deleted {path}."


class _Failing(ScriptedModel):
    """Answers in order, then fails (as a provider that signed out) or the person presses Stop."""

    failure: object = None
    answers: int = 1
    stop: object = None

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if len(self.seen) >= self.answers:
            if self.stop is not None:
                self.stop.set()
            if self.failure is not None:
                raise self.failure
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


@pytest.fixture
def chat(monkeypatch, tmp_path):
    from row_bot.application import attachments

    captures.clear()
    monkeypatch.setattr(attachments, "register_attachment", lambda conversation, name, data, **_lineage: {
        "attachment_ref": f"{conversation}:{name}", "mime_type": "video/mp4"})

    def start(*responses, tools=(record_page, stop_recording), **fields) -> AgentTurns:
        model = _Failing(responses=list(responses), seen=[], **fields)
        return AgentTurns(monkeypatch, model, list(tools))

    yield start
    recordings.stop_all(timeout=1)


def _only(conversation: AgentTurns) -> recordings.Recording:
    [record] = recordings.list_recordings(conversation.thread_id)
    return record


def test_a_turn_that_answers_without_stopping_its_recording_ends_it_and_the_video_is_saved(chat):
    conversation = chat(asks(call("record_page", "c1")), says("I opened the sign-up page."))

    events = conversation.send("Record the sign-up.")

    assert ("done", "I opened the sign-up page.") in events
    record = _only(conversation)
    assert (record.status, record.stopped_by, record.started_by) == ("saved", "turn_ended", "agent")
    assert record.turn == f"{conversation.thread_id}-turn-1"
    assert captures[0].stopped == ["turn_ended"]
    assert recordings.view(record)["stopped_by"] == "turn_ended"
    told = recordings.summary(record)
    assert told.startswith(f"Recording {record.recording_id}: stopped when the turn that started it ended. Saved ")
    assert told.endswith(" of Row-Bot's browser (1 KB) to this chat's files: present shows it to the person."), \
        "the next turn's model is told why it stopped"


def test_a_turn_whose_provider_signs_out_after_the_recording_started_ends_it(chat):
    """The incident: the recording started, then the next model call failed on a sign-out."""
    from row_bot.providers.runtime import ProviderSignInRequired

    conversation = chat(asks(call("record_page", "c1")), says("never"),
                        failure=ProviderSignInRequired("claude", "Claude", "Claude signed you out."))

    events = conversation.send("Record the sign-up.")

    assert [kind for kind, _ in events][-2:] == ["provider_refusal", "error"]
    record = _only(conversation)
    assert (record.status, record.stopped_by) == ("saved", "turn_ended")
    assert record.media_ref, "its video is in the chat's files, not lost"


def test_a_turn_that_fails_with_an_error_event_ends_its_recording(chat):
    conversation = chat(asks(call("record_page", "c1")), says("never"),
                        failure=RuntimeError("Error code: 503 - Service Unavailable"))

    events = conversation.send("Record the sign-up.")

    assert any(kind == "error" for kind, _ in events)
    assert (_only(conversation).status, _only(conversation).stopped_by) == ("saved", "turn_ended")


def test_the_persons_stop_ends_the_turns_recording(chat):
    """Stop closes the model's request, so the call fails; an answer that was ready could still be read back."""
    stop = threading.Event()
    conversation = chat(asks(call("record_page", "c1")), says("never"), stop=stop,
                        failure=ConnectionError("The request was closed."))

    events = conversation.send("Record the sign-up.", stop_event=stop)

    assert not {"done", "error"} & {kind for kind, _ in events}, "stopped before its answer, and not a failure"
    record = _only(conversation)
    assert stop.is_set() and (record.status, record.stopped_by) == ("saved", "turn_ended")


def test_a_turn_dropped_part_way_through_ends_its_recording(chat):
    """The chat stops reading a turn it stopped (or that Row-Bot closed): the run is closed where it was."""
    conversation = chat(asks(call("record_page", "c1")), says("never reached"))
    config = {"configurable": {"thread_id": conversation.thread_id, "generation_id": "dropped",
                               "runtime_surface": "normal_chat", "runtime_mode": "agent",
                               "approval_mode": "approve", "model_override": conversation.model_ref}}
    events = conversation.agent.stream_agent("Record the sign-up.", [], config)
    for kind, _payload in events:
        if kind == "tool_done":
            break
    assert _only(conversation).status == "recording"

    events.close()

    assert (_only(conversation).status, _only(conversation).stopped_by) == ("saved", "turn_ended")


def test_a_recording_the_agent_stopped_itself_is_left_as_it_was(chat):
    conversation = chat(asks(call("record_page", "c1")), asks(call("stop_recording", "c2")), says("Done."))

    conversation.send("Record the sign-up.")

    assert _only(conversation).stopped_by == "agent" and captures[0].stopped == ["agent"]


def test_a_turn_paused_for_the_person_keeps_its_recording_until_it_goes_on_and_ends(chat):
    conversation = chat(asks(call("record_page", "c1")), asks(call("delete_file", "c2", path="draft.txt")),
                        says("Deleted the draft."), tools=(record_page, delete_file))

    paused = conversation.send("Record deleting the draft.")

    assert any(kind == "interrupt" for kind, _ in paused)
    assert _only(conversation).status == "recording", "the turn waits for the person: it hasn't ended"

    conversation.answer(True, paused)

    assert (_only(conversation).status, _only(conversation).stopped_by) == ("saved", "turn_ended")


def test_an_invoked_turn_a_workflow_or_an_agent_runs_ends_its_recording_too(chat):
    conversation = chat(asks(call("record_page", "c1")), says("Recorded."))
    config = {"configurable": {"thread_id": conversation.thread_id, "generation_id": "workflow-run",
                               "runtime_surface": "workflow", "runtime_mode": "agent",
                               "approval_mode": "approve", "model_override": conversation.model_ref}}

    conversation.agent.invoke_agent("Record the sign-up.", [], config)

    record = _only(conversation)
    assert (record.turn, record.status, record.stopped_by) == ("workflow-run", "saved", "turn_ended")


def test_a_recording_the_person_started_carries_on_after_a_turn_ends(chat):
    conversation = chat(asks(call("record_page", "c1")), says("Recorded."))
    mine = recordings.start(conversation.thread_id, "screen", max_minutes=5, begin=_begin, started_by="person")

    conversation.send("Record the sign-up.")

    assert mine.status == "recording" and (mine.started_by, mine.turn) == ("person", "")
    [agents] = [record for record in recordings.list_recordings(conversation.thread_id) if record is not mine]
    assert agents.stopped_by == "turn_ended"
    assert recordings.end_turn(conversation.thread_id, "") == 0, "no turn ends a person's recording"
    assert mine.status == "recording"


def test_a_turn_ending_in_another_chat_leaves_this_chats_recording_alone(chat):
    conversation = chat(says("Hello."))
    record = recordings.start(conversation.thread_id, "browser", max_minutes=None, begin=_begin, turn="other-turn")

    conversation.send("Hi.")

    assert record.status == "recording"
    assert recordings.end_turn("another-chat", "other-turn") == 0 and record.status == "recording"
    assert recordings.end_turn(conversation.thread_id, "other-turn") == 1 and record.stopped_by == "turn_ended"


def test_who_started_a_recording_and_in_which_turn_is_kept_and_old_records_load_as_before(chat):
    conversation = chat(says("Hello."))
    record = recordings.start(conversation.thread_id, "browser", max_minutes=None, begin=_begin, turn="turn-7")
    recordings.stop(record.recording_id, by="agent")

    again = recordings._load(recordings._record_path(record))
    assert (again.started_by, again.turn, again.max_seconds) == ("agent", "turn-7", recordings.MAX_MINUTES * 60)

    import json

    path = recordings._record_path(record)
    old = {key: value for key, value in json.loads(path.read_text(encoding="utf-8")).items()
           if key not in {"started_by", "turn"}}
    path.write_text(json.dumps(old), encoding="utf-8")
    before = recordings._load(path)
    assert (before.started_by, before.turn, before.status) == ("agent", "", "saved"), "a record from 5.5 loads"



@tool
def record_screen() -> str:
    """Record the screen (as computer_record starts one: Row-Bot's, in this turn)."""
    from row_bot.agent import get_active_runtime_context

    record = recordings.start(get_active_runtime_context()["thread_id"], "screen", max_minutes=5, begin=_begin)
    return recordings.summary(record)


def _no_id(conversation: AgentTurns) -> dict:
    """A run with no turn id, as a caller that never gave one."""
    return {"configurable": {"thread_id": conversation.thread_id, "runtime_surface": "normal_chat",
                             "runtime_mode": "agent", "approval_mode": "approve",
                             "model_override": conversation.model_ref}}


def test_a_run_with_no_turn_id_ends_only_the_recording_it_started(chat):
    """Two runs in one chat, neither with a turn id, each start a recording: one ending stops its own only."""
    conversation = chat(asks(call("record_page", "c1")), asks(call("record_screen", "c2")), says("Recorded."),
                        tools=(record_page, record_screen))
    first = conversation.agent.stream_agent("Record the sign-up.", [], _no_id(conversation))
    for kind, _payload in first:
        if kind == "tool_done":
            break
    browser = recordings.active_for(conversation.thread_id, "browser")

    conversation.agent.invoke_agent("Record the screen too.", [], _no_id(conversation))

    screen = next(record for record in recordings.list_recordings(conversation.thread_id) if record.kind == "screen")
    assert (browser.turn, screen.turn) == ("", "")
    assert (screen.status, screen.stopped_by) == ("saved", "turn_ended"), "the run that ended stopped its own"
    assert browser.status == "recording", "and never the other run's, though it has no turn id either"

    first.close()

    assert (browser.status, browser.stopped_by) == ("saved", "turn_ended")


def test_a_run_with_no_turn_id_leaves_a_turns_recording_alone(chat):
    conversation = chat(says("Hello."))
    record = recordings.start(conversation.thread_id, "browser", max_minutes=None, begin=_begin, turn="turn-9")

    conversation.agent.invoke_agent("Hi.", [], _no_id(conversation))
    list(conversation.agent.stream_agent("Hi again.", [], _no_id(conversation)))

    assert record.status == "recording"
    assert recordings.end_turn(conversation.thread_id, "") == 0, "an empty turn id matches nothing"
    assert record.status == "recording"


@tool
def look_up() -> str:
    """Look something up."""
    return "Found it."


def test_a_recording_started_after_another_run_in_between_still_ends_with_its_own_run(chat):
    """A run with no turn id is half way when another runs from start to end beside it, on the same thread."""
    conversation = chat(asks(call("look_up", "c1")), says("Hello."), asks(call("record_page", "c2")),
                        says("I opened the sign-up page."), tools=(look_up, record_page))
    first = conversation.agent.stream_agent("Look it up, then record the sign-up.", [], _no_id(conversation))
    for kind, _payload in first:
        if kind == "tool_done":
            break

    list(conversation.agent.stream_agent("Hi.", [], _no_id(conversation)))
    list(first)

    record = _only(conversation)
    assert record.turn == ""
    assert (record.status, record.stopped_by) == ("saved", "turn_ended")


def test_a_recording_a_step_starts_after_the_run_it_asked_for_ends_with_the_steps_own_run(chat):
    """A step runs the agent again inside its own run, both with no turn id, and then starts a recording."""

    @tool
    def ask_then_record() -> str:
        """Ask a helper, then record this chat's page."""
        conversation.agent.invoke_agent("Is the page ready?", [], _no_id(conversation))
        return record_page.invoke({})

    conversation = chat(asks(call("ask_then_record", "c1")), says("It's ready."), says("I opened the sign-up page."),
                        tools=(ask_then_record,))
    conversation.agent.invoke_agent("Record the sign-up.", [], _no_id(conversation))

    record = _only(conversation)
    assert record.turn == ""
    assert (record.status, record.stopped_by) == ("saved", "turn_ended")


def _headless(conversation: AgentTurns, monkeypatch, tmp_path, *, throwaway: bool = False):
    """``row-bot run`` on the chat's agent, its output files written to ``out``."""
    from row_bot.headless import run as run_module
    from row_bot.headless.cli import RunOptions

    monkeypatch.setattr(run_module, "_setup", lambda options, data_dir: conversation.model_ref)
    monkeypatch.setattr(run_module, "_new_conversation", lambda model_ref, options: conversation.thread_id)
    options = RunOptions(task="Record it", workspace=tmp_path, model="test-model", approval="auto",
                         output_dir=tmp_path / "out")
    return run_module.run(options, data_dir=tmp_path / "data", throwaway=throwaway)


@pytest.mark.parametrize("slow", ["its last frames", "its save"])
def test_a_headless_run_ends_only_once_its_recordings_video_is_saved(chat, monkeypatch, tmp_path, capsys,
                                                                              slow):
    """``row-bot run`` ended its process while the video of a recording its turn left running was being saved."""
    from row_bot.application import attachments
    from row_bot.headless import run as run_module

    save, saving = attachments.register_attachment, threading.Event()
    say, said = run_module._say, threading.Event()

    def tell(line: str) -> None:
        say(line)
        said.set()

    def take_a_moment() -> None:
        """Until the run has said it waits, however slow the machine, then a moment more: a run that didn't wait
        would end first."""
        said.wait(10)
        threading.Event().wait(0.3)

    def slowly(*args, **fields):
        saving.set()
        take_a_moment()
        return save(*args, **fields)

    class Slow(_Capture):
        asked: str = ""

        def request_stop(self, reason: str) -> None:
            def end() -> None:
                if slow == "its last frames":
                    take_a_moment()
                finish(self, reason)

            # The turn's end asks, then the run's: as in the real recorders, one thread writes the video, once.
            if not self.asked:
                self.asked = reason
                threading.Thread(target=end, daemon=True).start()
                assert slow == "its last frames" or saving.wait(5)

    finish = _Capture.request_stop
    monkeypatch.setattr(run_module, "_say", tell)
    if slow == "its save":
        monkeypatch.setattr(attachments, "register_attachment", slowly)

    @tool
    def record_slowly() -> str:
        """Record this chat's page; its video takes a moment to save."""
        return recordings.summary(recordings.start(conversation.thread_id, "browser", max_minutes=None, begin=Slow))

    conversation = chat(asks(call("record_slowly", "c1")), says("I left it recording."), tools=(record_slowly,))
    result = _headless(conversation, monkeypatch, tmp_path)

    record = _only(conversation)
    assert (result.status, record.status, record.stopped_by) == ("done", "saved", "turn_ended")
    assert capsys.readouterr().err == ("row-bot run: saving a recording the task left running, 15 seconds at most "
                                       "(Ctrl+C to skip)\n")


def test_a_quit_while_a_recording_stops_keeps_why_it_stopped(chat):
    class Ending(_Capture):
        def request_stop(self, reason: str) -> None:
            self.stopped.append(reason)

    conversation = chat(says("Hello."))
    record = recordings.start(conversation.thread_id, "browser", max_minutes=None, begin=Ending, turn="turn-1")
    assert recordings.end_turn(conversation.thread_id, "turn-1") == 1

    recordings.stop_all(by="quit", timeout=0)

    assert record.stopped_by == "turn_ended"
    recordings.finished(record, "turn_ended", None)


@pytest.mark.parametrize("ends", ["at its limit", "on Ctrl+C"])
def test_a_save_that_hangs_never_hangs_a_headless_run_nor_changes_its_result(chat, monkeypatch, tmp_path, capsys, ends):
    import json
    import signal

    from row_bot.headless import run as run_module

    class Hung(_Capture):
        def request_stop(self, reason: str) -> None:
            self.stopped.append(reason)

    @tool
    def record_and_hang() -> str:
        """Record this chat's page; its video never saves."""
        return recordings.summary(recordings.start(conversation.thread_id, "browser", max_minutes=None, begin=Hung))

    conversation = chat(asks(call("record_and_hang", "c1")), says("I left it recording."), tools=(record_and_hang,))
    waits: list[float] = []
    wait = recordings.wait

    def pressed(record, timeout):
        waits.append(timeout)
        if timeout and len([one for one in waits if one]) == 1:  # Once: a second would stop the test session.
            signal.raise_signal(signal.SIGINT)
        return wait(record, timeout)

    if ends == "on Ctrl+C":
        monkeypatch.setattr(recordings, "wait", pressed)
    else:
        monkeypatch.setattr(run_module, "SAVE_SECONDS", 0.3)

    result = _headless(conversation, monkeypatch, tmp_path)

    record = _only(conversation)
    assert (result.status, result.exit_code, result.answer) == ("done", 0, "I left it recording.")
    assert json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))["status"] == "done"
    said = capsys.readouterr().err.splitlines()
    assert len(said) == 2 and said[1].startswith("row-bot run: a recording wasn't saved in time.")
    assert said[1].endswith(str(recordings.working_path(record)))
    assert ends == "at its limit" or max(waits) < 1, "Ctrl+C is seen between short waits"
    recordings.finished(record, "error", None)


@pytest.mark.parametrize("throwaway", [False, True])
@pytest.mark.parametrize("fault", [OSError(errno.ENOSPC, "No space left on device"),
                                   sqlite3.OperationalError("database is locked")], ids=["disk full", "locked"])
def test_a_headless_run_says_where_a_video_that_couldnt_be_saved_is(chat, monkeypatch, tmp_path, capsys, fault,
                                                                    throwaway):
    """The run said nothing, called it saved when the database was locked, and deleted the video (5.6)."""
    from row_bot.application import attachments

    def fail(*_args, **_fields):
        raise fault

    from row_bot.headless import run as run_module

    conversation = chat(asks(call("record_page", "c1")), says("Recorded."))
    monkeypatch.setattr(attachments, "register_attachment", fail)
    monkeypatch.setattr(run_module, "_forget", lambda _data_dir: None)  # It closes the database the tests share.
    result = _headless(conversation, monkeypatch, tmp_path, throwaway=throwaway)

    said = capsys.readouterr().err
    assert result.status == "done"
    record = _only(conversation)
    assert (record.status, record.problem, record.media_ref) == ("failed", "not_saved", "")
    assert said == "row-bot run: a recording couldn't be saved to its chat" + (
        "; it goes with the run's throwaway data folder\n" if throwaway else
        f". Its video is kept: {recordings.working_path(record)}\n")
    assert recordings.working_path(record).read_bytes() == _MP4


def test_a_headless_run_that_left_no_recording_waits_for_nothing_and_says_nothing(chat, monkeypatch, tmp_path, capsys):
    conversation = chat(asks(call("record_page", "c1")), asks(call("stop_recording", "c2")), says("Recorded."))
    monkeypatch.setattr(recordings, "wait", lambda *_args: pytest.fail("it waited"))

    result = _headless(conversation, monkeypatch, tmp_path)

    assert (result.status, _only(conversation).status) == ("done", "saved")
    assert capsys.readouterr().err == ""


def test_two_runs_taking_turns_on_one_thread_each_end_only_their_own_recording(chat):
    """Two streamed runs, neither with a turn id, step by step in turn; each starts a recording."""
    conversation = chat(asks(call("look_up", "c1")), asks(call("look_up", "c2")),
                        asks(call("record_page", "c3")), asks(call("record_screen", "c4")),
                        says("The first is done."), says("The second is done."),
                        tools=(look_up, record_page, record_screen))

    def step(events) -> None:
        for kind, _payload in events:
            if kind == "tool_done":
                return

    first = conversation.agent.stream_agent("Record the page.", [], _no_id(conversation))
    second = conversation.agent.stream_agent("Record the screen.", [], _no_id(conversation))
    for events in (first, second, first, second):
        step(events)
    page = recordings.active_for(conversation.thread_id, "browser")
    screen = recordings.active_for(conversation.thread_id, "screen")

    list(first)
    assert (page.status, page.stopped_by) == ("saved", "turn_ended")
    assert screen.status == "recording", "the other run's goes on"
    list(second)
    assert (screen.status, screen.stopped_by) == ("saved", "turn_ended")
