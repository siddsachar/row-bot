"""A larger job is checked against the request once before its reply goes out (5.6).

Real turns through ``agent.stream_agent`` with a scripted model and fake tools: what the person sees, what the model
is sent, and everything that must end a turn as before.
"""

from __future__ import annotations

import json
import threading
import time

import pytest
from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk
from langchain_core.tools import StructuredTool

from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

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

        def send_gmail_message(body: str) -> str:
            return tool("send_gmail_message")(body=body)

        def delegate_work(objective: str) -> str:
            return tool("delegate_work")(objective=objective)

        def task_run_now(task_id: str) -> str:
            return tool("task_run_now")(task_id=task_id)

        tools = [StructuredTool.from_function(func=function, name=function.__name__, description="A tool.")
                 for function in (write_file, workspace_read_file, run_command, wait_for, send_gmail_message, delegate_work,
                                  task_run_now)]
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


def _is_note(message) -> bool:
    return (getattr(message, "additional_kwargs", None) or {}).get("row_bot_note") == "final_check"


def _notes(model) -> list[str]:
    """Each check's note, once: it stays in every request of its check."""
    return list(dict.fromkeys(message.content for request in model.seen for message in request if _is_note(message)))


def _fails_at(monkeypatch, model, request: int, error: Exception, *, after: str = "") -> None:
    """The model's *request*-th call (from 0) breaks off, after it has written *after*."""
    stream = type(model)._stream
    broke: list[bool] = []

    def writes(self, messages, *args, **kwargs):
        if len(self.seen) == request and not broke:
            broke.append(True)
            if after:
                yield ChatGenerationChunk(message=AIMessageChunk(content=after, id="broken"))
            raise error
        yield from stream(self, messages, *args, **kwargs)

    monkeypatch.setattr(type(model), "_stream", writes)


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


@pytest.mark.parametrize("mode, checked", [("approve", 0), ("auto", 1), ("full", 1)])
@pytest.mark.parametrize("elsewhere", [{"turn_kind": "workflow"}, {"runtime_surface": "channel"}], ids=["workflow", "chat app"])
def test_no_card_of_the_check_holds_up_a_workflow_or_a_chat_app(turns, elsewhere, mode, checked):
    chat, model = turns(*_work(5), says("Done."), says("Done."), approval_mode=mode)
    chat.send(ASK, **elsewhere)
    assert len(_notes(model)) == checked


def test_the_person_can_turn_it_off(turns):
    from row_bot import data_paths

    chat, model = turns(*_work(5), says("Done."), says("unused"))
    settings = data_paths.get_row_bot_data_dir() / "user_config.json"
    settings.write_text(json.dumps({"check_larger_jobs": False}), encoding="utf-8")
    events = chat.send(ASK)
    assert _notes(model) == [] and _words(events) == _done(events) == "Done."


def test_the_note_stays_after_the_reply_it_is_about_until_the_check_ends(turns):
    """Without it the model would take its reply for sent and end on "I checked it", all the person then gets."""
    chat, model = turns(*_work(5), says("All of it is in."), asks(call("workspace_read_file", "a", file_path="a.md")),
                        asks(call("workspace_read_file", "b", file_path="b.md")), says("All of it is in, and read."),
                        says("You're welcome."))
    chat.send(ASK)
    chat.send("Thank you!")

    checks, later = model.seen[6:9], model.seen[9]
    places = [next(index for index, message in enumerate(request) if _is_note(message)) for request in checks]
    assert len(set(places)) == 1 and len({request[places[0]].content for request in checks}) == 1
    assert all(request[places[0] - 1].content == "All of it is in." for request in checks)
    # A later turn is sent what the person got: the final reply alone, and no note.
    assert not any(_is_note(message) for message in later)
    assert [message.content for message in later if message.type == "ai" and message.content] == ["All of it is in, and read."]


def test_what_was_sent_is_not_sent_again_and_what_was_forgotten_still_goes_out_once(turns):
    sent: list[str] = []

    def note_it(name, args):
        if name == "send_gmail_message":
            sent.append(args["body"])

    def mail(index, body):
        return asks(call("send_gmail_message", f"m{index}", body=body))

    chat, model = turns(*_work(4), mail(1, "See you on Friday."), says("It is in, and the mail is out."),
                        mail(2, "A correction: see you on Friday."), says("It is in. The mail says Friday, not Saturday."),
                        on_call=note_it)
    events = chat.send(ASK)
    assert sent == ["See you on Friday."]
    assert any("send_gmail_message already ran" in str(message.content) for message in model.seen[-1])
    assert "isn't repeated or followed up" in " ".join(_notes(model)[0].split())
    assert _done(events) == "It is in. The mail says Friday, not Saturday."

    sent.clear()
    chat, _model = turns(*_work(5), says("It is in."), mail(1, "See you on Friday."), mail(2, "And bring cake."),
                         says("It is in, and the mail is out."), on_call=note_it)
    chat.send(ASK)
    assert sent == ["See you on Friday."]


def _mail(index, body="See you on Friday."):
    return asks(call("send_gmail_message", f"m{index}", body=body))


def _delegates():
    return asks(call("delegate_work", "d", objective="Send the mail."))


def _helper(parent, *steps, status="completed", name="helper", known=True):
    """A helper of the chat *parent*, as the runner keeps one: its run, and its own chat with *steps*."""
    from langchain_core.messages import HumanMessage

    from row_bot import agent_runs, threads

    thread = f"{parent}-{name}"
    agent_runs.create_agent_run(kind="subagent", status=status, parent_thread_id=parent, thread_id=thread)
    threads.create_thread(name, thread_id=thread)
    if known:
        threads.append_checkpoint_messages(thread, [HumanMessage(content="Send the mail."), *steps])
    return thread


def _sent(result="Sent."):
    from langchain_core.messages import ToolMessage

    return [_mail(1), *([ToolMessage(content=result, tool_call_id="m1")] if result else [])]


STARTED = '{"message":"Child Agent completed.","ok":true,"run":{}}'


@pytest.fixture
def job(turns):
    """job(*replies, helped=...): what the job and its check sent, where a helper *helped* before the closing."""

    def run(*replies, helped=None, mode="full", at="delegate_work", started=STARTED):
        sent: list[str] = []

        def note_it(name, args):
            if name == "send_gmail_message":
                sent.append(args["body"])
            if name == at and helped is not None:
                helped(chat.thread_id)

        chat, model = turns(*replies, on_call=note_it, approval_mode=mode, results={"delegate_work": started})
        events = chat.send(ASK)
        assert len(_notes(model)) == 1
        results = [str(message.content) for message in model.seen[-1] if message.type == "tool"]
        return sent, results, _done(events)

    return run


@pytest.mark.parametrize("mode", ["approve", "auto", "full"])
def test_what_a_helper_sent_is_not_sent_again(job, mode):
    sent, results, answer = job(_delegates(), *_work(4), says("It is in."), _mail(2), says("It is in, and the mail is out."),
                                helped=lambda chat: _helper(chat, *_sent()), mode=mode)
    assert sent == [] and "send_gmail_message already ran" in results[-1]
    assert answer == "It is in, and the mail is out."


@pytest.mark.parametrize("mode", ["approve", "auto", "full"])
def test_the_check_starts_no_helper_that_could_send_it_again(job, mode):
    started = []
    sent, results, _answer = job(_mail(1), *_work(4), says("It is in."), _delegates(), says("The mail is out."),
                                 helped=started.append, mode=mode)
    assert sent == ["See you on Friday."] and started == []
    assert "none of these starts while you check" in results[-1]


def test_what_a_helpers_helper_sent_counts_too_also_when_it_ended_during_the_check(job):
    def helped(chat):
        if not under:
            under.append(_helper(chat, says("I looked."), name="first"))

    def ends_late(chat):
        _helper(under[0], *_sent(), name="second")

    under: list[str] = []
    late = [asks(call("workspace_read_file", "look", file_path="a.md"))]

    def both(chat):
        helped(chat)
        ends_late(chat)

    sent, _results, _answer = job(_delegates(), *_work(4), says("It is in."), _mail(2), says("Done."), helped=both)
    assert sent == []

    sent, _results, _answer = job(*_work(4), says("It is in."), *late, _mail(2), says("Done."), at="workspace_read_file",
                                  helped=lambda chat: _helper(chat, *_sent()))
    assert sent == []


@pytest.mark.parametrize("helped", [
    lambda chat: _helper(chat, says("On it."), status="running"),
    lambda chat: _helper(chat, says("May I?"), status="waiting_approval"),
    lambda chat: _helper(chat, known=False),
    lambda chat: _helper(chat, *_sent(result="")),
    lambda chat: _helper(chat, *_sent("Error: the connection timed out")),
    lambda chat: None,
], ids=["still works", "waits for its card", "its chat can't be read", "stopped while it sent", "may have sent", "deleted"])
def test_nothing_goes_out_when_what_a_helper_did_is_not_known(job, helped):
    sent, _results, _answer = job(_delegates(), *_work(4), says("It is in."), _mail(2), says("Done."), helped=helped)
    assert sent == []


def test_nothing_goes_out_after_a_workflow_the_job_started(job):
    sent, results, _answer = job(asks(call("task_run_now", "t", task_id="1")), *_work(4), says("It is in."), _mail(2),
                                 says("Done."))
    assert sent == [] and "can't tell" in results[-1]


@pytest.mark.parametrize("helped", [
    lambda chat: _helper(chat, says("I only looked.")),
    lambda chat: _helper(chat, *_sent("Error: no such address")),
], ids=["it only looked", "its mail didn't go out"])
def test_what_no_helper_sent_still_goes_out_once(job, helped):
    sent, results, _answer = job(_delegates(), *_work(4), says("It is in."), _mail(2), _mail(3, "And bring cake."), says("Done."),
                                 helped=helped)
    assert sent == ["See you on Friday."] and "send_gmail_message already ran" in results[-1]


def test_a_helper_of_an_earlier_job_does_not_hold_this_one_back(turns):
    from row_bot import agent_runs

    sent: list[str] = []
    chat, _model = turns(*_work(4), says("It is in."), _mail(2), says("Done."),
                         on_call=lambda name, args: sent.append(name) if name == "send_gmail_message" else None)
    _helper(chat.thread_id, *_sent())
    conn = agent_runs._get_conn()
    conn.execute("UPDATE agent_runs SET created_at = '2020-01-01T00:00:00', updated_at = '2020-01-01T00:00:00'")
    conn.commit()
    conn.close()
    chat.send(ASK)
    assert sent == ["send_gmail_message"]


@pytest.mark.parametrize("name, args, refused", [
    ("delegate_work", {}, True), ("agent_retry", {}, True), ("agent_message", {}, True), ("conversation_start", {}, True),
    ("conversation_send", {}, True), ("task_run_now", {}, True), ("wait_for", {}, True),
    ("task_create", {"delay_minutes": 1, "prompts": ["Send it."]}, True), ("task_create", {"run_at": "2030-01-01T09:00"}, True),
    ("task_create", {"delay_minutes": 5, "notify_only": True}, False), ("task_create", {"schedule": "daily:09:00"}, False),
    ("agent_status", {}, False), ("agent_wait", {}, False), ("agent_stop", {}, False), ("workspace_edit_file", {}, False)])
def test_what_hands_work_on_waits_until_the_check_is_over(name, args, refused):
    from langchain_core.messages import HumanMessage

    from row_bot import final_check

    before = [HumanMessage(content=ASK), says("It is in.")]
    during = [before[0], final_check.fold(before[1])]
    known = {"reaches_out": lambda _name: False, "helpers": lambda _began, _started: []}
    assert bool(final_check.refusal(during, name, args, **known)) is refused
    assert not final_check.refusal(before, name, args, **known)


def test_a_send_that_may_have_worked_is_not_tried_again():
    from langchain_core.messages import HumanMessage, ToolMessage

    from row_bot import final_check

    def again(result, out=True):
        job = [HumanMessage(content=ASK), asks(call("mcp_acme_sendEmail", "m1")),
               ToolMessage(content=result, tool_call_id="m1"), final_check.fold(says("It is out."))]
        return final_check.sent_before(job, "mcp_acme_sendEmail", reaches_out=lambda _name: out)

    assert again("Sent.") and again("Error: the connection timed out") and again("It said nothing.")
    assert not again("Error: no such address") and not again("Cancelled: the person said no") and not again("Sent.", out=False)


def test_a_job_whose_agents_still_work_is_not_over(turns, monkeypatch):
    from row_bot import agent_orchestrator

    asked: list[tuple[str, str]] = []

    def working(thread_id, generation_id):
        asked.append((thread_id, generation_id))
        return len(asked) <= 2  # They finish while the closing is written: too late to hold it back.

    monkeypatch.setattr(agent_orchestrator, "waits_for_agents", working)
    chat, model = turns(*_work(5), says("My agents are on it."))
    events = chat.send(ASK)
    assert _notes(model) == [] and _words(events) == "My agents are on it."
    assert asked[0] == (chat.thread_id, f"{chat.thread_id}-turn-1")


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


@pytest.mark.parametrize("saving", [0, 0.05])
def test_stop_during_the_check_leaves_the_first_closing(turns, monkeypatch, saving):
    """Also when the chat's steps reach the disk later than the Stop: LangGraph saves them beside the run."""
    from langgraph.checkpoint.sqlite import SqliteSaver

    save = SqliteSaver.put
    monkeypatch.setattr(SqliteSaver, "put", lambda *args: (time.sleep(saving), save(*args))[1])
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


@pytest.mark.parametrize("after", ["", "All of it is in, and I also"])
def test_a_check_that_broke_off_ends_the_turn_with_the_first_closing(turns, monkeypatch, after):
    """Done, not failed: a workflow sends a failed message again and would do the whole job twice. What the check had
    begun to write was never shown, so nothing vanishes."""
    chat, model = turns(*_work(5), says("All of it is in."), says("unused"))
    _fails_at(monkeypatch, model, 6, RuntimeError("the connection was closed"), after=after)

    events = chat.send(ASK)

    assert _words(events) == _done(events) == "All of it is in." and events[-1][0] == "done"
    assert "error" not in [kind for kind, _payload in events]


@pytest.mark.parametrize("ends", ["error", "stop", "no words", "well"])
def test_a_turn_that_is_not_streamed_has_the_same_answer(turns, monkeypatch, ends):
    from row_bot import agent, threads

    stop = threading.Event()
    look = asks(call("workspace_read_file", "r", file_path="a.md"))
    last = [says(""), says("")] if ends == "no words" else [says("All of it is in, and read.")]
    chat, model = turns(*_work(5), says("All of it is in."), look, *last, streams=False,
                        on_call=lambda name, _args: stop.set() if ends == "stop" and name.endswith("read_file") else None)
    generate = type(model)._generate

    def answer(self, messages, *args, **kwargs):
        if ends == "error" and len(self.seen) == 7:
            raise RuntimeError("the connection was closed")
        return generate(self, messages, *args, **kwargs)

    monkeypatch.setattr(type(model), "_generate", answer)
    config = {"configurable": {
        "thread_id": chat.thread_id, "generation_id": "invoked", "runtime_surface": "normal_chat",
        "runtime_mode": "agent", "approval_mode": "full", "model_override": chat.model_ref}}
    if ends == "stop":
        with pytest.raises(agent.TaskStoppedError):
            agent.invoke_agent(ASK, [], config, stop_event=stop)
    else:
        expected = "All of it is in, and read." if ends == "well" else "All of it is in."
        assert agent.invoke_agent(ASK, [], config, stop_event=stop) == expected
    words = [message.content for message in threads.get_latest_checkpoint_messages(chat.thread_id)
             if message.type == "ai" and message.content]
    assert words == ["All of it is in, and read." if ends == "well" else "All of it is in."]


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
    assert _words(events) == "All of it is in." and events[-1][0] == "done"
    assert backup.EVENT not in [kind for kind, _ in events]
    # Before the job is answered the backup takes over as ever.
    assert backup.EVENT in [kind for kind, _ in chat_that_fails_at(3)]


_REPLIES = {
    "words": "The page is up to date.\n",
    "claude": [
        {"type": "thinking", "thinking": "The times first.", "signature": "c2lnbmVkLW9uZQ=="},
        {"type": "text", "text": "The times are in."},
        {"type": "thinking", "thinking": "And the number.", "signature": "c2lnbmVkLXR3bw=="},
        {"type": "text", "text": " The number is right.", "citations": [
            {"type": "web_search_result_location", "url": "https://example.com", "title": "Club", "cited_text": "12",
             "encrypted_index": "aW5kZXg="}]}],
    "responses": [
        {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "c2VjcmV0"},
        {"type": "text", "text": "The page is up to date.", "id": "msg_1", "annotations": []}],
    "gemini": [
        {"type": "thinking", "thinking": "Reading it.", "signature": "c2lnbmVk"},
        {"type": "text", "text": "The page is up to date.", "extras": {"signature": "dGV4dC1zaWduZWQ="}}],
}


def _as_sent(kind: str, messages: list):
    """*messages* as the transport of *kind* puts them into its request."""
    if kind == "claude":
        from langchain_anthropic.chat_models import _format_messages
        return _format_messages(messages)
    if kind == "responses":
        from langchain_openai.chat_models.base import _construct_responses_api_input
        return _construct_responses_api_input(messages)
    if kind == "gemini":
        from langchain_google_genai.chat_models import _parse_chat_history
        return _parse_chat_history(messages, model="gemini-3-flash")
    from langchain_openai.chat_models.base import _convert_message_to_dict
    return [_convert_message_to_dict(message) for message in messages]


@pytest.mark.parametrize("kind", sorted(_REPLIES))
def test_the_model_reads_its_own_reply_back_exactly_as_it_wrote_it(kind):
    """A changed thinking block, or one without its signature or place, is a request the provider refuses."""
    from langchain_core.messages import AIMessage, HumanMessage
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

    from row_bot import final_check
    from row_bot.threads import context_boundary_digest

    content = _REPLIES[kind]
    wrote = AIMessage(id="closing", content=content, response_metadata={"id": "resp_1", "model_provider": {
        "claude": "anthropic", "responses": "openai", "gemini": "google_genai"}.get(kind, "openai")})
    ask = HumanMessage(id="ask", content=ASK)
    serde = JsonPlusSerializer()
    folded = serde.loads_typed(serde.dumps_typed(final_check.fold(wrote)))
    assert not final_check._text_of(folded), "whatever reads the chat's replies finds no words in it"

    during = final_check.during_the_check([ask, folded])
    note = final_check.with_note(during, [ask, folded])[2]
    assert during[1].content == content
    assert _as_sent(kind, [*during, note]) == _as_sent(kind, [ask, wrote, note])

    back = final_check.put_back(folded)
    assert back.content == content and _as_sent(kind, [ask, back]) == _as_sent(kind, [ask, wrote])
    # A summary that took the reply in is good for it in every one of these states.
    assert len({context_boundary_digest([ask, each], 2, "agent") for each in (wrote, folded, during[1], back)}) == 1


def test_a_check_ends_where_the_person_writes_again():
    from langchain_core.messages import AIMessage, HumanMessage

    from row_bot import final_check

    folded = final_check.fold(AIMessage(id="closing", content="All in."))
    sent_meanwhile = HumanMessage(content="And the poster.", additional_kwargs={"mid_turn": True})
    assert final_check.first_answer_alone([HumanMessage(content=ASK), folded, sent_meanwhile]) == 1
    assert final_check.first_answer_alone([HumanMessage(content=ASK), folded, HumanMessage(content="Something else.")]) is None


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
