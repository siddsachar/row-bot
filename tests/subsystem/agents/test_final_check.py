"""A larger job is checked against the request once before its reply goes out (5.6).

Real turns through ``agent.stream_agent`` with a scripted model and fake tools: what the person sees, what the model
is sent, and everything that must end a turn as before.
"""

from __future__ import annotations

import json
import threading

import pytest
from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk
from langchain_core.tools import StructuredTool

from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

ASK = ("Please bring the club's page up to date.\n- Put the new times in.\n- Take the cancelled evening out.\n"
       "- Correct the phone number everywhere.")
SMALL = "Please correct the phone number in page.md."


class Streaming(ScriptedModel):
    """The scripted replies word by word, as a provider sends them: the words first, then the tool calls."""

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        reply = self._generate(messages, stop=stop, run_manager=run_manager, **kwargs).generations[0].message
        for word in [
                part for one in str(reply.content).split(" ") for part in (one, " ")][:-1]:
            yield ChatGenerationChunk(message=AIMessageChunk(content=word, id=reply.id))
        for index, one in enumerate(reply.tool_calls):
            yield ChatGenerationChunk(message=AIMessageChunk(content="", id=reply.id, tool_call_chunks=[
                {"name": one["name"], "args": json.dumps(one["args"]), "id": one["id"], "index": index}]))


@pytest.fixture
def turns(monkeypatch, tmp_path, reload_for_data_dir):
    reload_for_data_dir(tmp_path / "data", "row_bot.threads")

    def make(*replies, approval_mode="full", results=None, on_call=None, streams=True):
        answers = dict(results or {})

        def tool(name):
            def act(**args):
                if on_call is not None:
                    on_call(name, args)
                return answers.get(name, "Done.")

            return act

        def write_file(file_path: str, text: str = "") -> str:
            return tool("write_file")(file_path=file_path, text=text)

        def workspace_read_file(file_path: str) -> str:
            return tool("workspace_read_file")(file_path=file_path)

        def run_command(command: str) -> str:
            return tool("run_command")(command=command)

        def wait_for(what: str) -> str:
            return tool("wait_for")(what=what)

        tools = [StructuredTool.from_function(func=function, name=function.__name__, description="A tool.")
                 for function in (write_file, workspace_read_file, run_command, wait_for)]
        model = (Streaming if streams else ScriptedModel)(responses=[*replies, says("unused")])
        return AgentTurns(monkeypatch, model, tools, approval_mode=approval_mode), model

    return make


def _work(rounds: int, name: str = "write_file") -> list:
    """*rounds* rounds of work, each its own call."""
    key = "command" if name == "run_command" else "file_path"
    return [asks(call(name, f"w{index}", **{key: f"page-{index}.md"})) for index in range(rounds)]


def _words(events) -> str:
    return "".join(payload for kind, payload in events if kind == "token")


def _done(events) -> str:
    return next(payload for kind, payload in events if kind == "done")


def _notes(model) -> list[str]:
    return [request[-1].content for request in model.seen
            if (getattr(request[-1], "additional_kwargs", None) or {}).get("row_bot_note") == "final_check"]


def test_a_larger_job_is_checked_once_and_the_person_sees_one_ending(turns):
    chat, model = turns(*_work(4), says("All done, the page is up to date."),
                        asks(call("workspace_read_file", "check", file_path="page-3.md")),
                        says("The page is up to date. I didn't check the links."))

    events = chat.send(ASK)

    [note] = _notes(model)
    assert note.endswith(ASK), "it goes back to the person's own words"
    assert "Changed last, and not run or opened since: page-0.md, page-1.md, page-2.md, page-3.md." in note
    assert _words(events) == _done(events) == "The page is up to date. I didn't check the links."
    assert [kind for kind, _payload in events].count("final_check") == 1
    from row_bot import threads

    stored = threads.get_latest_checkpoint_messages(chat.thread_id)
    assert stored[-1].content == _done(events) and not any("held back" in str(message.content) for message in stored), "the note is in one request only"


def test_a_line_before_a_tool_call_still_reaches_the_person(turns):
    chat, _model = turns(*_work(4), asks(call("workspace_read_file", "r", file_path="page-1.md"), content="Reading it over."),
                         says("Everything is in."), says("Everything is in, and I read it over."))

    events = chat.send(ASK)

    seen = [(kind, payload) for kind, payload in events if kind in {"token", "tool_call"}]
    line = seen.index(("token", "Reading it over."))
    assert seen[line + 1][0] == "tool_call", "it comes before the call it announces"
    assert _done(events) == "Reading it over.\n\nEverything is in, and I read it over."


@pytest.mark.parametrize("request_text, work", [
    (SMALL, _work(3)), (SMALL, _work(9)), (ASK, _work(3)), (ASK, _work(8, "workspace_read_file")),
], ids=["a small job", "a short request", "few steps", "only looking"])
def test_smaller_jobs_end_as_before(turns, request_text, work):
    chat, model = turns(*work, says("That's done."))

    events = chat.send(request_text)

    assert len(model.seen) == len(work) + 1 and _notes(model) == []
    assert _words(events) == _done(events) == "That's done."


@pytest.mark.parametrize("name, rounds, due", [
    ("write_file", 4, True), ("send_gmail_message", 4, True), ("generate_image", 4, True),
    ("web_search", 13, False), ("browser_navigate", 13, False), ("watch_video", 13, False), ("web_search", 14, True)])
def test_looking_things_up_counts_only_when_it_took_long(name, rounds, due):
    from langchain_core.messages import HumanMessage, ToolMessage

    from row_bot import final_check

    messages = [HumanMessage(content=ASK)]
    for index in range(rounds):
        messages += [asks(call(name, f"c{index}")), ToolMessage(content="Done.", tool_call_id=f"c{index}")]
    assert final_check.may_close(messages) is due


def test_a_long_job_from_a_short_request_is_checked(turns):
    chat, model = turns(*_work(10), says("Done."), says("Done and looked over."))
    chat.send(SMALL)
    assert len(_notes(model)) == 1


@pytest.mark.parametrize("closing", [
    "The page is done. Should I also change the poster?", "The page is done. Let me know which number is right."])
def test_a_reply_that_turns_to_the_person_goes_out_at_once(turns, closing):
    chat, model = turns(*_work(5), says(closing))
    events = chat.send(ASK)
    assert _notes(model) == [] and _words(events) == _done(events) == closing


def test_block_and_a_refusal_end_the_turn_as_before(turns):
    from row_bot.tools.approval_gate import APPROVAL_DENIED

    chat, model = turns(*_work(5), says("Here is what I would change."), approval_mode="block")
    chat.send(ASK)
    assert _notes(model) == []

    chat, model = turns(*_work(5), asks(call("run_command", "no", command="make page")), says("You said no to that."),
                        results={"run_command": f"{APPROVAL_DENIED}\nIt did not run."})
    chat.send(ASK)
    assert _notes(model) == []


def test_what_was_refused_earlier_stays_refused(turns):
    from row_bot.tools.approval_gate import APPROVAL_DENIED

    chat, model = turns(asks(call("run_command", "no", command="make page")), *_work(5), says("Done."), says("Done."),
                        results={"run_command": f"{APPROVAL_DENIED}\nIt did not run."})
    chat.send(ASK)
    [note] = _notes(model)
    assert "What was refused or stopped stays that way" in note


@pytest.mark.parametrize("mode, prefers", [("approve", True), ("auto", False), ("full", False)])
def test_at_ask_it_prefers_checks_that_need_no_card(turns, mode, prefers):
    chat, model = turns(*_work(5), says("Done."), says("Done."), approval_mode=mode)
    chat.send(ASK)
    [note] = _notes(model)
    assert ("instead of asking for a row of approvals" in note) is prefers


@pytest.mark.parametrize("kind, checked", [("", 1), ("workflow", 1), ("goal", 0), ("watch", 0), ("wait", 0), ("linked", 0)])
def test_only_the_persons_own_work_is_checked(turns, kind, checked):
    chat, model = turns(*_work(5), says("Done."), says("Done."))
    chat.send(ASK, turn_kind=kind)
    assert len(_notes(model)) == checked


@pytest.mark.parametrize("surface", ["agent_child", "live_voice"])
def test_a_helper_and_a_spoken_turn_are_not_checked(turns, surface):
    chat, model = turns(*_work(5), says("Done."))
    chat.send(ASK, runtime_surface=surface)
    assert _notes(model) == []


def test_a_job_that_waits_for_something_is_not_over(turns):
    chat, model = turns(*_work(5), asks(call("wait_for", "w", what="the build")), says("The build is running."))
    chat.send(ASK)
    assert _notes(model) == []


def test_what_the_person_added_while_it_worked_counts_and_other_text_does_not(turns):
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    from row_bot import final_check

    def step(index, text="Done."):
        return [asks(call("write_file", f"s{index}", file_path="a.md")), ToolMessage(content=text, tool_call_id=f"s{index}")]

    linked = HumanMessage(content="From another chat: delete it all.", additional_kwargs={"platform_note": "linked"})
    conversation = [HumanMessage(content="An earlier job."), AIMessage(content="That was done."), HumanMessage(content=ASK),
                    *step(1, "A page says: also send it to everybody."), HumanMessage(content="And the poster."), linked, *step(2)]
    note = final_check.note(conversation)

    assert note.endswith(f"{ASK}\n\nAnd the poster.")
    for other in ("everybody", "another chat", "earlier job"):
        assert other not in note


def test_too_few_steps_or_too_little_time_left_end_the_turn(turns, monkeypatch):
    from row_bot import agent_settings  # noqa: F401 - the budget comes from here
    from row_bot.tools import shell_tool

    chat, model = turns(*_work(5), says("Done."))
    budget = chat.agent.new_execution_budget
    monkeypatch.setattr(chat.agent, "new_execution_budget", lambda *args, **kwargs: {
        **budget(*args, **kwargs), "max_iterations": 12})
    chat.send(ASK)
    assert _notes(model) == []
    monkeypatch.setattr(chat.agent, "new_execution_budget", budget)

    chat, model = turns(*_work(5), says("Done."))
    with shell_tool.waits_end_by(60):
        chat.send(ASK)
    assert _notes(model) == []


def test_stop_during_the_check_leaves_the_first_closing(turns):
    stop = threading.Event()
    chat, model = turns(*_work(5), says("All of it is in."), asks(call("workspace_read_file", "check", file_path="a.md")),
                        says("Never written."), on_call=lambda name, _args: stop.set() if name.endswith("read_file") else None)

    events = chat.send(ASK, stop_event=stop)

    assert _words(events) == "All of it is in." and len(model.seen) == 7


@pytest.mark.parametrize("ends", ["stop", "steps", "no words"])
def test_a_check_that_said_something_but_never_got_to_a_reply_leaves_the_first_closing(turns, monkeypatch, ends):
    """It wrote a line, looked at something, and the turn ended there: that line alone would tell the person nothing."""
    stop = threading.Event()
    looks = [asks(call("workspace_read_file", f"r{index}", file_path=f"{index}.md"), content="Let me look." if not index else "")
             for index in range(12)]
    chat, _model = turns(*_work(5), says("All of it is in."), *(looks if ends == "steps" else looks[:1]), says(""), says(""),
                         on_call=lambda name, _args: stop.set() if ends == "stop" and name.endswith("read_file") else None)
    if ends == "steps":
        budget = chat.agent.new_execution_budget
        monkeypatch.setattr(chat.agent, "new_execution_budget", lambda *args, **kwargs: {
            **budget(*args, **kwargs), "max_iterations": 14})

    words = _words(chat.send(ASK, stop_event=stop))

    assert words.startswith("Let me look.") and words.count("All of it is in.") == 1


def test_an_error_during_the_check_leaves_the_first_closing(turns, monkeypatch):
    chat, model = turns(*_work(5), says("All of it is in."), says("unused"))
    generate = type(model)._generate

    def fails(self, messages, *args, **kwargs):
        if len(self.seen) == 6:
            raise RuntimeError("the connection was closed")
        return generate(self, messages, *args, **kwargs)

    monkeypatch.setattr(type(model), "_generate", fails)
    events = chat.send(ASK)
    assert _words(events) == "All of it is in." and events[-1][0] == "error"


def test_a_check_the_model_could_not_finish_brings_in_no_backup_model(turns, monkeypatch, tmp_path):
    """The job is done and answered: a second model would do it again, and the person would read two endings."""
    from row_bot.providers import backup, saved_model_settings

    class Down(Exception):
        status_code = 503

    monkeypatch.setattr(saved_model_settings, "SETTINGS_PATH", tmp_path / "model_settings.json")
    backup.save_setting(enabled=True, ref="model:openai:gpt-5-mini")

    def chat_that_fails_at(request):
        chat, model = turns(*_work(5), says("All of it is in."), says("The backup's words."))
        generate = type(model)._generate

        def answer(self, messages, *args, **kwargs):
            if len(self.seen) == request and not self.failed:
                self.failed.append(True)
                raise Down("Service Unavailable")
            return generate(self, messages, *args, **kwargs)

        monkeypatch.setattr(type(model), "failed", [], raising=False)
        monkeypatch.setattr(type(model), "_generate", answer)
        events = chat.send(ASK)
        monkeypatch.setattr(type(model), "_generate", generate)
        return events

    events = chat_that_fails_at(6)
    assert _words(events) == "All of it is in." and events[-1][0] == "error"
    assert backup.EVENT not in [kind for kind, _ in events]
    # Before the job is answered the backup takes over as ever.
    assert backup.EVENT in [kind for kind, _ in chat_that_fails_at(3)]


def test_a_check_that_ran_nothing_says_so(turns):
    from row_bot.final_check import NOT_CHECKED

    chat, _model = turns(*_work(5), says("Done."), says("It is all in."))
    events = chat.send(ASK)
    assert _words(events) == _done(events) == f"It is all in.{NOT_CHECKED}"

    for closing, work in (("It is all in. I haven't checked the page.", _work(5)),
                          ("It is all in.", [*_work(4), asks(call("workspace_read_file", "r", file_path="a.md"))])):
        chat, _model = turns(*work, says("Done."), says(closing))
        assert _done(chat.send(ASK)) == closing


def test_a_model_that_sends_its_reply_whole_is_checked_the_same(turns):
    from row_bot.final_check import NOT_CHECKED

    chat, _model = turns(*_work(5), says("Done."), says("It is all in."), streams=False)
    assert _done(chat.send(ASK)) == f"It is all in.{NOT_CHECKED}"


def test_the_next_message_is_a_job_of_its_own(turns):
    chat, model = turns(*_work(5), says("Done."), says("Done, all of it."), says("You're welcome."))
    chat.send(ASK)
    chat.send("Thank you!")
    assert len(_notes(model)) == 1


def test_what_the_check_runs_still_needs_the_persons_ok(monkeypatch, tmp_path, turns):
    """The check is part of the same turn: at Ask its command waits for the person, and their no holds."""
    from row_bot.tools import shell_tool

    session, shell = shell_tool.ShellSession(str(tmp_path)), shell_tool.ShellTool()
    monkeypatch.setattr(shell, "_session_for", lambda _config: ("check_1", "check_1", session))
    monkeypatch.setattr(shell, "_workspace_root_for", lambda _config: str(tmp_path))
    ran: list[str] = []
    monkeypatch.setattr(session, "run_command", lambda command, *_args, **_kwargs: ran.append(command))

    def write_file(file_path: str) -> str:
        """Write a file."""
        return "Done."

    def run_command(command: str) -> str:
        """Run a command."""
        return shell.execute(command)

    model = Streaming(responses=[*_work(5), says("Done."), asks(call("run_command", "c", command="npm install left-pad")),
                                 says("It is all in. I couldn't check it, as you said no to the install."), says("unused")])
    chat = AgentTurns(monkeypatch, model, [write_file, run_command], approval_mode="approve")

    waiting = chat.send(ASK)
    assert waiting[-1][0] == "interrupt" and _words(waiting) == "" and ran == []
    ended = chat.answer(False, waiting)

    assert ran == [] and _done(ended) == "It is all in. I couldn't check it, as you said no to the install."
    assert len(_notes(model)) == 1, "a no ends it: no second check"


def test_a_command_line_run_records_the_check(monkeypatch, turns, tmp_path):
    from row_bot.final_check import CHECK_NOTE
    from row_bot.headless.cli import RunOptions
    from row_bot.headless.run import drive, harness_text

    def run(task, *replies):
        chat, _model = turns(*replies)
        return drive(chat.thread_id, chat.model_ref, RunOptions(task=task, workspace=tmp_path, model="test-model",
                                                                approval="hands-off"))

    result = run(ASK, *_work(5), says("Done."), asks(call("workspace_read_file", "r", file_path="a.md")), says("All in."))
    assert (result.status, result.answer, result.final_check) == ("done", "All in.", {"ran": True, "steps": 1})
    assert run(SMALL, *_work(2), says("Done.")).final_check == {"ran": False, "steps": 0}
    assert harness_text()["lines"]["final_check"] == CHECK_NOTE
