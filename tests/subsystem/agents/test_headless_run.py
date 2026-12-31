"""``row-bot run`` answers what waits for a person as nobody can, and leaves a valid ATIF trajectory.

Real Agent turns (``agent.stream_agent`` on the graph ``AgentTurns`` builds) with a scripted model and fake
tools, driven by the headless run's own turn loop (``headless.run.drive``):

- under Ask, an action that needs approval is refused, does not run, and the run goes on to its answer;
- under Auto, the reviewer decides first, and only what it would ask the person about is refused;
- under Hands-off, it runs;
- a question to the person goes on with its recommended option;
- a provider error and the round ceiling end the run with their own exit codes;
- the model reads the headless lines (``harness_text``) in a run, and the app's own lines in the app;
- only a run tells the model to solve a published benchmark task rather than look up its answers.
"""

from __future__ import annotations

import json
import threading

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

import row_bot.agent as agent_module
from row_bot import agent_settings, approval_review, prompts, questions, threads
from row_bot.application import conversation_followups
from row_bot.approval_review import ReviewVerdict
from row_bot.headless import atif
from row_bot.headless.cli import APPROVALS, EXIT_BUDGET, EXIT_DONE, EXIT_PROVIDER, EXIT_REFUSED, RunOptions
from row_bot.headless.run import drive, harness_text
from row_bot.tools import approval_gate
from tests.helpers.atif_schema import problems
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

# The run's command waits come from row_bot.tools.shell_tool (OS-sensitive), and SIGTERM differs by OS.
pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

DELETED: list[str] = []
QUESTION = {"header": "Which", "question": "Which file should go?", "multi_select": False,
            "options": [{"label": "old.txt (Recommended)"}, {"label": "new.txt"}]}


@tool
def delete_file(path: str) -> str:
    """Delete one of the person's files (asks first)."""
    refusal = approval_gate.gate_action({"tool": "delete_file", "label": "Delete a file",
                                         "description": f"Delete {path}"})
    if refusal:
        return refusal
    DELETED.append(path)
    return f"Deleted {path}."


@tool
def wait_for(kind: str, label: str, then: str = "", in_minutes: float = 0) -> str:
    """Wait for something and carry on here when it happens (the app's own wait tool)."""
    from row_bot.tools.waits_tool import _wait_for

    return _wait_for(kind=kind, label=label, then=then, in_minutes=in_minutes)


TOOLS = [delete_file, questions.build_tool(), wait_for]


@pytest.fixture(autouse=True)
def _nothing_deleted_yet():
    DELETED.clear()


def _turns(monkeypatch, *replies, approval: str = "ask", model=None):
    model = model or ScriptedModel(responses=list(replies), seen=[])
    return AgentTurns(monkeypatch, model, TOOLS, approval_mode=APPROVALS[approval]), model


def _run(monkeypatch, tmp_path, *replies, approval: str = "ask", model=None):
    turns, model = _turns(monkeypatch, *replies, approval=approval, model=model)
    options = RunOptions(task="Delete old.txt", workspace=tmp_path, model="test-model", approval=approval)
    return drive(turns.thread_id, turns.model_ref, options), model, turns


def _tool_results(model: ScriptedModel) -> list[str]:
    return [str(message.content) for message in model.seen[-1] if message.type == "tool"]


def test_under_ask_an_action_that_needs_approval_is_refused_and_the_run_goes_on(monkeypatch, tmp_path):
    result, model, _ = _run(monkeypatch, tmp_path, asks(call("delete_file", "d1", path="old.txt")),
                            says("I couldn't delete old.txt: nobody approved it."))

    assert DELETED == []
    assert _tool_results(model) == [approval_gate.NO_PERSON_REFUSAL]
    assert result.answer == "I couldn't delete old.txt: nobody approved it."
    assert [item["tool"] for item in result.refused_actions] == ["delete_file"]
    assert "old.txt" in result.refused_actions[0]["what"]
    assert (result.status, result.exit_code) == ("refused", EXIT_REFUSED)


def test_in_the_app_the_persons_no_keeps_the_apps_own_line(monkeypatch):
    turns, model = _turns(monkeypatch, asks(call("delete_file", "d1", path="old.txt")), says("I won't."))

    turns.answer(False, turns.send("Delete old.txt"))

    assert DELETED == []
    [refusal] = _tool_results(model)
    assert refusal.startswith(approval_gate.APPROVAL_DENIED) and refusal != approval_gate.NO_PERSON_REFUSAL


def test_under_hands_off_the_action_runs(monkeypatch, tmp_path):
    result, _, _ = _run(monkeypatch, tmp_path, asks(call("delete_file", "d1", path="old.txt")),
                        says("Deleted old.txt."), approval="hands-off")

    assert DELETED == ["old.txt"]
    assert (result.status, result.exit_code, result.refused_actions) == ("done", EXIT_DONE, [])


@pytest.mark.parametrize(("verdict", "deleted", "status"), [("approve", ["old.txt"], "done"), ("ask", [], "refused")])
def test_under_auto_the_reviewer_decides_and_what_it_would_ask_you_is_refused(monkeypatch, tmp_path,
                                                                              verdict, deleted, status):
    seen: list[dict] = []

    def review(payload, *, risks=(), **_kwargs):
        seen.append(dict(payload))
        return ReviewVerdict(verdict, "The task asks to delete old.txt." if verdict == "approve" else "Unclear.")

    monkeypatch.setattr(approval_review, "review", review)
    result, model, _ = _run(monkeypatch, tmp_path, asks(call("delete_file", "d1", path="old.txt")), says("Done."),
                            approval="auto")

    assert [item["tool"] for item in seen] == ["delete_file"]
    assert DELETED == deleted
    assert result.status == status
    if verdict == "ask":
        assert _tool_results(model) == [approval_gate.NO_PERSON_REFUSAL]


def test_a_question_for_the_person_is_answered_that_no_person_is_there(monkeypatch, tmp_path):
    result, model, _ = _run(monkeypatch, tmp_path, asks(call("ask_person", "q1", questions=[QUESTION])),
                            says("I went with old.txt."))

    [answer] = _tool_results(model)
    assert json.loads(answer)["outcome"] == "no_person"
    assert result.unanswered_questions == 1
    assert (result.status, result.exit_code, result.answer) == ("done", EXIT_DONE, "I went with old.txt.")


def test_in_the_app_an_unanswered_question_keeps_the_apps_own_answer(monkeypatch):
    turns, model = _turns(monkeypatch, asks(call("ask_person", "q1", questions=[QUESTION])), says("Went on."))
    [waiting] = [payload for kind, payload in turns.send("Delete old.txt") if kind == "interrupt"]

    list(turns.agent.resume_stream_agent([], turns.config, False,
                                         resume_values=questions.resume_values(waiting, questions.timed_out())))

    [answer] = _tool_results(model)
    assert json.loads(answer)["outcome"] == "timed_out"


class _FailingModel(ScriptedModel):
    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(list(messages))
        raise RuntimeError("Error code: 401 - the key was refused")


def test_a_provider_error_ends_the_run_with_its_own_exit_code(monkeypatch, tmp_path):
    result, _, _ = _run(monkeypatch, tmp_path, model=_FailingModel(responses=[says("unused")], seen=[]))

    assert (result.status, result.exit_code) == ("provider_error", EXIT_PROVIDER)
    assert result.reason


def _thought_to_the_limit() -> AIMessage:
    return AIMessage(content="", additional_kwargs={"reasoning_content": "Let me think about every file."},
                     response_metadata={"finish_reason": "length"})


def test_a_reply_cut_off_while_thinking_does_not_end_the_run(monkeypatch, tmp_path):
    """Asked the same again, this model thinks to its reply limit again, which ended the run after its good steps."""
    from row_bot.providers.transports.openai_compatible import ChatOpenAICompatible
    from tests.helpers.fake_chat_endpoint import MODEL, ScriptedReply, calls, fake_chat_endpoint, text

    thought = ScriptedReply(reasoning="Let me think about every file.", finish="length")
    with fake_chat_endpoint([thought]) as fake:
        def reply_to(body):
            results = sum(item["role"] == "tool" for item in body["messages"])
            if not body.get("tools") or str(body["messages"][-1]["content"]).startswith("Row-Bot note"):
                return text("Deleted both.") if results == 2 else calls(("delete_file", {"path": f"{results}.txt"}))
            return thought

        fake.reply_to = reply_to
        model = ChatOpenAICompatible(model_name=MODEL, base_url=fake.url, endpoint={
            "provider_id": "custom_openai_run", "transport": "openai_chat"})
        result, _, _ = _run(monkeypatch, tmp_path, model=model, approval="hands-off")

    assert DELETED == ["0.txt", "1.txt"]
    assert (result.status, result.exit_code, result.answer) == ("done", EXIT_DONE, "Deleted both.")
    assert len(fake.agent_requests()) == 6, "each step's reply was cut off once, and each got one next try"


def test_two_in_a_row_end_the_run_saying_what_happened(monkeypatch, tmp_path):
    result, model, _ = _run(monkeypatch, tmp_path, _thought_to_the_limit(), _thought_to_the_limit(), says("unused"))

    assert (result.status, result.exit_code, result.answer) == ("provider_error", EXIT_PROVIDER, "")
    assert "used its whole reply limit on thinking" in result.reason
    assert len(model.seen) == 2


def _wrap_up_model(monkeypatch) -> ScriptedModel:
    """The model the round ceiling's wrap-up is asked of, scripted."""
    wrap_up = ScriptedModel(responses=[says("Partial: nothing was deleted.")], seen=[])
    monkeypatch.setattr(agent_module, "_chat_only_llm", lambda *args, **kwargs: wrap_up)
    monkeypatch.setattr(agent_settings, "_round_ceiling", None)
    agent_settings.limit_rounds(1)
    return wrap_up


def _wrap_up_text(wrap_up: ScriptedModel) -> str:
    return "\n".join(str(message.content) for request in wrap_up.seen for message in request)


def test_the_round_ceiling_ends_the_run_as_a_budget_with_the_headless_wrap_up(monkeypatch, tmp_path):
    wrap_up = _wrap_up_model(monkeypatch)
    result, _, _ = _run(monkeypatch, tmp_path, asks(call("ask_person", "q1", questions=[])),
                        asks(call("ask_person", "q2", questions=[])))

    assert (result.status, result.exit_code) == ("budget", EXIT_BUDGET)
    assert agent_module.HEADLESS_WRAP_UP in _wrap_up_text(wrap_up)


def test_in_the_app_the_round_ceilings_wrap_up_is_the_apps_own(monkeypatch):
    wrap_up = _wrap_up_model(monkeypatch)
    turns, _ = _turns(monkeypatch, asks(call("ask_person", "q1", questions=[])))

    assert any(kind == "terminal" for kind, _payload in turns.send("Delete old.txt"))

    assert wrap_up.seen and agent_module.HEADLESS_WRAP_UP not in _wrap_up_text(wrap_up)


def test_a_reply_that_stops_on_its_next_step_gets_the_headless_carry_on(monkeypatch, tmp_path):
    result, model, turns = _run(monkeypatch, tmp_path, says("Next, I'll delete old.txt."), says("Done."))

    assert result.prompts == ["Delete old.txt", conversation_followups.HEADLESS_CARRY_ON_PROMPT]
    assert any(message.type == "human" and conversation_followups.HEADLESS_CARRY_ON_PROMPT in str(message.content)
               for message in model.seen[-1])
    app = conversation_followups.followup_after(turns.thread_id, "Next, I'll delete old.txt.", turns.model_ref)
    assert app is not None and app.prompt == conversation_followups.CARRY_ON_PROMPT


def test_progress_before_a_tool_does_not_replace_a_completed_json_answer(monkeypatch, tmp_path):
    _stop_check_says(monkeypatch, "YES")
    answer = '{"deleted": true}'
    result, model, _ = _run(
        monkeypatch, tmp_path,
        asks(call("delete_file", "d1", path="old.txt"), content="I'm checking the file now."),
        says(answer), approval="hands-off",
    )

    assert DELETED == ["old.txt"]
    assert result.turns == 1
    assert result.answer.endswith(answer)
    assert len(model.seen) == 2


def test_streamed_progress_before_a_tool_does_not_trigger_a_completed_reply_again(monkeypatch, tmp_path):
    _stop_check_says(monkeypatch, "YES")
    turns, _ = _turns(monkeypatch, says("unused"))
    answer = '{"supplier": "Acorn"}'
    calls = []

    def stream(*_args, **_kwargs):
        calls.append(True)
        if len(calls) > 1:
            yield "token", "Done."
            yield "done", "Done."
            return
        yield "token", "I'm checking the saved supplier now."
        yield "tool_call", {"name": "search_memory", "args": {"query": "supplier"}}
        yield "tool_done", {"name": "search_memory", "content": "Supplier: Acorn"}
        yield "token", answer
        yield "done", "I'm checking the saved supplier now.\n" + answer

    monkeypatch.setattr(agent_module, "stream_agent", stream)
    options = RunOptions(task="Return the supplier as JSON", workspace=tmp_path, model="test-model")
    result = drive(turns.thread_id, turns.model_ref, options)

    assert result.turns == 1
    assert len(calls) == 1
    assert result.answer.endswith(answer)
    assert result.tool_calls == 1


def test_an_unfinished_final_reply_still_carries_on_after_progress_and_a_tool(monkeypatch, tmp_path):
    _stop_check_says(monkeypatch, "YES")
    result, _, _ = _run(
        monkeypatch, tmp_path,
        asks(call("delete_file", "d1", path="old.txt"), content="I'm checking the file now."),
        says("Next, I'll check the folder is empty."), says("Done."), approval="hands-off",
    )

    assert result.turns == 2
    assert result.answer == "Done."


def _stop_check_says(monkeypatch, answer: str) -> None:
    """The chat model's stop check answers *answer* (it can't be reached in these tests otherwise)."""
    from types import SimpleNamespace

    from langchain_core.messages import AIMessage

    from row_bot import models
    from row_bot.providers import resolution

    monkeypatch.setattr(resolution, "resolve_provider_config", lambda *a, **k: SimpleNamespace(selection_ref="m"))
    monkeypatch.setattr(models, "get_llm_for", lambda *a, **k: SimpleNamespace(
        invoke=lambda messages: AIMessage(content=answer)))


def test_a_run_carries_on_again_after_a_carry_on_that_used_tools(monkeypatch, tmp_path):
    _stop_check_says(monkeypatch, "YES")
    result, _, _ = _run(monkeypatch, tmp_path, says("Next, I'll delete old.txt."),
                        asks(call("delete_file", "d1", path="old.txt")), says("Next, I'll check the folder is empty."),
                        says("Done."), approval="hands-off")

    carry_on = conversation_followups.HEADLESS_CARRY_ON_PROMPT
    assert result.prompts == ["Delete old.txt", carry_on, carry_on]
    assert result.status == "done" and result.answer == "Done." and not result.reason


def test_a_carry_on_that_ran_no_tool_ends_the_run_and_says_work_was_still_owed(monkeypatch, tmp_path):
    _stop_check_says(monkeypatch, "YES")
    result, _, _ = _run(monkeypatch, tmp_path, says("Next, I'll delete old.txt."),
                        says("Next, I'll check the folder is empty."), says("Done."))

    assert result.prompts == ["Delete old.txt", conversation_followups.HEADLESS_CARRY_ON_PROMPT]
    assert result.status == "done" and "still says what it would do next" in result.reason


def test_a_second_carry_on_needs_a_clear_yes_from_the_stop_check(monkeypatch, tmp_path):
    _stop_check_says(monkeypatch, "Okay, it seems so.")
    result, _, _ = _run(monkeypatch, tmp_path, says("Next, I'll delete old.txt."),
                        asks(call("delete_file", "d1", path="old.txt")), says("Next, I'll check the folder is empty."),
                        says("Done."), approval="hands-off")

    assert result.prompts == ["Delete old.txt", conversation_followups.HEADLESS_CARRY_ON_PROMPT]


def test_the_missing_file_check_comes_once_per_run(monkeypatch, tmp_path):
    check = conversation_followups.Followup(kind="carry_on", prompt=conversation_followups.file_check_prompt(["a.txt"]),
                                            note=conversation_followups.FILE_CHECK_NOTE)
    monkeypatch.setattr(conversation_followups, "followup_after", lambda *args, **kwargs: check)
    result, _, _ = _run(monkeypatch, tmp_path, says("I saved a.txt."), asks(call("delete_file", "d1", path="old.txt")),
                        says("I saved a.txt again."), says("unused"), approval="hands-off")

    assert result.prompts == ["Delete old.txt", check.prompt]


BUILD_WAIT = call("wait_for", "w1", kind="time", label="the build has had time to finish", in_minutes=30,
                  then="Report the build.")


@pytest.fixture
def polls(monkeypatch) -> list[str]:
    """Each look a run takes at its waits, with no pause between them."""
    from row_bot import waits
    from row_bot.headless import run as run_module

    looked: list[str] = []
    real = waits.next_turn
    monkeypatch.setattr(run_module, "WAIT_POLL_SECONDS", 0)
    monkeypatch.setattr(waits, "next_turn", lambda conversation_id, now=None: looked.append(conversation_id)
                        or real(conversation_id, now))
    return looked


def test_a_run_waits_for_the_wait_its_model_set_then_carries_on_and_answers(monkeypatch, tmp_path, polls):
    import time
    from types import SimpleNamespace

    from row_bot import waits

    # The clock moves ten minutes each time a wait reads it: the half-hour wait ends after a few looks.
    clock = iter(range(int(time.time()), 2**40, 600))
    monkeypatch.setattr(waits, "time", SimpleNamespace(time=lambda: float(next(clock))))
    result, model, turns = _run(monkeypatch, tmp_path, asks(BUILD_WAIT),
                                says("The build is running; I'll carry on automatically once it finishes."),
                                says("The build is done: 3 tests pass."))

    assert len(polls) > 1, "the run waited, looking until the wait ended"
    assert result.prompts[1].startswith("Checked back: the build has had time to finish.")
    assert "What you said to do then: Report the build." in result.prompts[1]
    assert (result.status, result.exit_code, result.answer) == ("done", EXIT_DONE, "The build is done: 3 tests pass.")
    assert waits.waiting(turns.thread_id) == []
    # A published trace shows that turn came from Row-Bot's wait, not from the task.
    assert result.waits == [{"label": "the build has had time to finish", "outcome": "happened"}]


def test_the_time_limit_ends_a_run_that_still_waits_with_a_plain_reason(monkeypatch, tmp_path, polls):
    from types import SimpleNamespace

    from row_bot import waits
    from row_bot.headless import run as run_module

    class _Timer:
        """--timeout's timer, run out by hand once the run is waiting."""

        def __init__(self, seconds, run_out):
            self.daemon, self.run_out = False, run_out
            timers.append(self)

        def start(self):
            pass

        def cancel(self):
            pass

    timers: list[_Timer] = []
    monkeypatch.setattr(run_module, "threading", SimpleNamespace(Event=__import__("threading").Event, Timer=_Timer))
    real = waits.next_turn
    monkeypatch.setattr(waits, "next_turn", lambda conversation_id, now=None: (timers[0].run_out(),
                                                                                       real(conversation_id, now))[1])
    turns, _ = _turns(monkeypatch, asks(BUILD_WAIT), says("I'll carry on once the build finishes."), says("unused"))
    options = RunOptions(task="Build it", workspace=tmp_path, model="test-model", approval="ask", timeout=600)

    result = drive(turns.thread_id, turns.model_ref, options)

    assert (result.status, result.exit_code) == ("budget", EXIT_BUDGET)
    assert result.reason == ("the run's --timeout of 600 seconds ran out while it waited for "
                             "“the build has had time to finish”")
    assert result.prompts == ["Build it"]
    assert waits.waiting(turns.thread_id) == [], "a run that gave up leaves no wait to start a turn later"
    assert result.waits == [{"label": "the build has had time to finish", "outcome": "timed_out"}]


def test_a_run_with_nothing_to_wait_for_ends_at_once(monkeypatch, tmp_path, polls):
    result, _, _ = _run(monkeypatch, tmp_path, says("Nothing to delete: old.txt isn't there."))

    assert (result.status, result.prompts, polls) == ("done", ["Delete old.txt"], [])


def test_only_a_run_tells_the_model_to_solve_a_benchmark_task_rather_than_look_up_its_answers(monkeypatch,
                                                                                              tmp_path):
    """L1-7 (the owner, 10 Dec): scored harnesses fail a trial that reads hidden tests or the reference solution.
    Chats never get the line, so a person automating their own coursework is untouched."""
    _, run_model, _ = _run(monkeypatch, tmp_path, says("Done."))
    turns, app_model = _turns(monkeypatch, says("Done."))
    list(turns.send("Delete old.txt"))

    assert prompts.COMMAND_LINE_RUN_GUIDELINE in str(run_model.seen[0][0].content)
    assert app_model.seen and prompts.COMMAND_LINE_RUN_GUIDELINE not in str(app_model.seen[0][0].content)
    assert harness_text()["lines"]["benchmark_task"] == prompts.COMMAND_LINE_RUN_GUIDELINE


@pytest.mark.parametrize("small_context", [False, True])
def test_a_runs_benchmark_line_reaches_both_prompt_sizes_and_ends_the_tool_use_rules(small_context):
    with prompts.for_a_command_line_run():
        prompt = prompts.get_agent_system_prompt(small_context=small_context)

    rules = prompt[prompt.index("TOOL USE GUIDELINES:"):]
    assert rules.index(prompts.COMMAND_LINE_RUN_GUIDELINE) > rules.index("look up information")
    assert prompts.COMMAND_LINE_RUN_GUIDELINE not in prompts.get_agent_system_prompt(small_context=small_context)


def test_the_conversation_is_a_valid_atif_trajectory_that_names_its_harness_text(monkeypatch, tmp_path):
    result, _, turns = _run(monkeypatch, tmp_path, asks(call("delete_file", "d1", path="old.txt")),
                            says("I couldn't delete old.txt."))
    usage = {"calls": 2, "input_tokens": 300, "output_tokens": 40, "cache_read_tokens": 100, "cost_usd": 0.0012}
    text = harness_text()

    document = atif.trajectory(threads.get_latest_checkpoint_messages(turns.thread_id), session_id=turns.thread_id,
                               agent_version="9.9.9", model_name=turns.model_ref, prompts=result.prompts, usage=usage,
                               extra={"status": result.status}, agent_extra={"harness_text": text})

    assert problems(document) == []
    assert document["agent"]["extra"]["harness_text"] == text
    assert approval_gate.NO_PERSON_REFUSAL in text["lines"].values() and len(text["sha256"]) == 64
    people = [step for step in document["steps"] if step["source"] == "user" and "extra" not in step]
    assert [step["message"] for step in people] == ["Delete old.txt"]
    agents = [step for step in document["steps"] if step["source"] == "agent"]
    assert [call["function_name"] for call in agents[0]["tool_calls"]] == ["delete_file"]
    [observed] = agents[0]["observation"]["results"]
    assert (observed["source_call_id"], observed["content"]) == ("d1", approval_gate.NO_PERSON_REFUSAL)
    assert agents[-1]["message"] == "I couldn't delete old.txt."
    assert document["final_metrics"] == {
        "total_prompt_tokens": 300, "total_completion_tokens": 40, "total_cached_tokens": 100,
        "total_cost_usd": 0.0012, "total_steps": len(document["steps"]), "extra": {"model_calls": 2}}


def test_a_run_does_not_offer_present_as_it_has_no_chat_to_show_finals_in(monkeypatch, tmp_path):
    """T7 (Terminal-Bench, 5 Dec): offering present cost a round in 9 trials."""
    from row_bot.tools import registry

    offered: list[list[str]] = []

    def stream_agent(prompt, tools, config, *, stop_event=None):
        offered.append(list(tools))
        yield ("done", "Done.")

    monkeypatch.setattr(agent_module, "stream_agent", stream_agent)
    assert registry.is_enabled("presentation"), "on in the app"
    result = drive("run-thread", "test-model", RunOptions(task="Fix the build", workspace=tmp_path, model="test-model"))

    assert result.answer == "Done." and offered
    assert "presentation" not in offered[0] and "filesystem" in offered[0]


def test_a_tool_turned_on_in_a_run_isnt_promised_to_it(monkeypatch, tmp_path):
    """The run was told "ready in your next turn", got one without the tool and spent it looking (19 Dec)."""
    from row_bot.tools import registry
    from row_bot.tools.row_bot_status_tool import _update_setting

    on = {"filesystem"}
    monkeypatch.setattr(registry, "is_enabled", lambda name: name in on)
    monkeypatch.setattr(registry, "set_enabled", lambda name, value: on.add(name))

    @tool
    def row_bot_update_setting(setting: str, value: str) -> str:
        """Change one of Row-Bot's settings."""
        return _update_setting(setting, value)

    monkeypatch.setitem(globals(), "TOOLS", [row_bot_update_setting])
    result, model, _ = _run(monkeypatch, tmp_path, asks(call("row_bot_update_setting", "s1", setting="tool_toggle",
                            value="vision:on")), says("I couldn't look at the picture here."), approval="hands-off")

    [heard] = _tool_results(model)
    assert on == {"filesystem", "vision"}
    assert "without Vision: don't look for that here" in heard and "next turn" not in heard
    assert (result.status, result.turns) == ("done", 1)


def test_a_run_with_a_timeout_ends_a_commands_wait_before_the_run_does(monkeypatch, tmp_path):
    """T4 follow-up (7 Dec): run_command's ten-minute waits outlasted the benchmark's time budget."""
    from row_bot.tools import shell_tool

    given: list[float] = []

    @tool
    def build() -> str:
        """Run the build (run_command, asking for its longest wait)."""
        given.append(shell_tool._wait_seconds(shell_tool.MAX_WAIT_MINUTES))
        return "Background process proc-1: still running."

    model = ScriptedModel(responses=[asks(call("build", "c1")), says("The build carries on.")], seen=[])
    turns = AgentTurns(monkeypatch, model, [build], approval_mode=APPROVALS["ask"])
    options = RunOptions(task="Build it", workspace=tmp_path, model="test-model", approval="ask", timeout=300)

    drive(turns.thread_id, turns.model_ref, options)

    assert len(given) == 1 and 230 < given[0] <= 240, "it waits until a minute before the run's five are up"
    assert shell_tool._wait_seconds(shell_tool.MAX_WAIT_MINUTES) == 600, "after the run, as before"


def test_the_time_limit_ends_a_request_the_model_has_not_answered(monkeypatch, tmp_path):
    """U52: the run waited for the answer, however late, and a model that never answers was asked again and again."""
    from types import SimpleNamespace

    from row_bot.cancellation import current_cancellation_scope
    from row_bot.headless import run as run_module

    ended: list[str] = []
    timers: list = []

    def timer(_seconds, run_out):
        """--timeout's timer, run out by hand while the request waits."""
        timers.append(run_out)
        return SimpleNamespace(daemon=False, start=lambda: None, cancel=lambda: None)

    class SilentModel(ScriptedModel):
        """What a provider's request does: it waits for the answer, or for the Stop it registered with."""

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            scope = current_cancellation_scope()
            threading.Timer(0.05, timers[0]).start()
            if scope is None or not scope.stop_event.wait(20):
                ended.append("waited it out")
            else:
                ended.append(scope.reason)
            raise InterruptedError("execution_cancelled")

    monkeypatch.setattr(run_module, "threading", SimpleNamespace(Event=threading.Event, Timer=timer))
    turns = AgentTurns(monkeypatch, SilentModel(responses=[], seen=[]), TOOLS, approval_mode=APPROVALS["ask"])
    options = RunOptions(task="Delete old.txt", workspace=tmp_path, model="test-model", approval="ask", timeout=60)

    result = drive(turns.thread_id, turns.model_ref, options)

    assert set(ended) == {"time_limit"}
    assert (result.status, result.exit_code) == ("budget", EXIT_BUDGET)
    assert result.reason == "the run's --timeout of 60 seconds ran out"


def test_sigterm_stops_a_run_that_still_writes_what_it_did(monkeypatch, tmp_path):
    """T6 (6 Dec): a benchmark that stopped a run at its time limit got no trajectory and no summary."""
    import signal

    from row_bot.cancellation import current_cancellation_scope
    from row_bot.headless import run as run_module

    before = signal.getsignal(signal.SIGTERM)

    @tool
    def build() -> str:
        """Run the build (stopped from outside meanwhile)."""
        if signal.getsignal(signal.SIGTERM) == before:
            return "SIGTERM isn't caught: sending it would end the test process"
        signal.raise_signal(signal.SIGTERM)  # Handled in the main thread, as a real one is.
        return "stopped" if current_cancellation_scope().stop_event.wait(20) else "built"

    model = ScriptedModel(responses=[asks(call("build", "b1")), says("unused")], seen=[])
    turns = AgentTurns(monkeypatch, model, [build], approval_mode=APPROVALS["ask"])
    monkeypatch.setattr(run_module, "_setup", lambda options, data_dir: turns.model_ref)
    monkeypatch.setattr(run_module, "_new_conversation", lambda model_ref, options: turns.thread_id)
    out = tmp_path / "out"
    options = RunOptions(task="Build it", workspace=tmp_path, model="test-model", approval="ask", output_dir=out)

    result = run_module.run(options, data_dir=tmp_path / "data", throwaway=False)

    assert (result.status, result.exit_code) == ("budget", EXIT_BUDGET)
    assert result.reason == "the run was stopped from outside (SIGTERM) before it finished"
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "budget"
    trajectory = json.loads((out / "trajectory.json").read_text(encoding="utf-8"))
    assert problems(trajectory) == []
    assert [step["message"] for step in trajectory["steps"] if step["source"] == "user"][0] == "Build it"
    assert signal.getsignal(signal.SIGTERM) == before, "the process's own handler is back"


@pytest.mark.parametrize("service", ["youcom", "searchapi"])
def test_a_runs_log_never_holds_the_words_searched(monkeypatch, tmp_path, caplog, service):
    """Privacy: a search's words sit in its request's address, which the HTTP library logs unless it is told not to."""
    import logging
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from row_bot.headless import run as run_module
    from row_bot.tools import searchapi_search_tool, youcom_search_tool

    asked: list[str] = []

    class Service(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_args):
            pass

    caplog.set_level(logging.INFO)  # As the launcher leaves it.
    caplog.set_level(logging.NOTSET, logger="httpx")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr("row_bot.api_keys.get_key", lambda _name: "synthetic-key")
    out = tmp_path / "out"
    with ThreadingHTTPServer(("127.0.0.1", 0), Service) as server:
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        address = f"http://127.0.0.1:{server.server_port}/search"
        monkeypatch.setattr(youcom_search_tool, "YOUCOM_SEARCH_URL", address)
        monkeypatch.setattr(searchapi_search_tool, "SEARCHAPI_URL", address)
        engine = {"youcom": youcom_search_tool.YouComSearchTool,
                  "searchapi": searchapi_search_tool.SearchApiSearchTool}[service]().as_langchain_tool()
        model = ScriptedModel(responses=[asks(call(engine.name, "s1", query="wortsuche")), says("Done.")], seen=[])
        turns = AgentTurns(monkeypatch, model, [engine], approval_mode=APPROVALS["ask"])
        monkeypatch.setattr(run_module, "_setup", lambda options, data_dir: turns.model_ref)
        monkeypatch.setattr(run_module, "_new_conversation", lambda model_ref, options: turns.thread_id)
        run_module.run(RunOptions(task="Look it up", workspace=tmp_path, model="test-model", approval="ask",
                                  output_dir=out), data_dir=tmp_path / "data", throwaway=False)
        server.shutdown()

    assert len(asked) == 1 and "wortsuche" in asked[0]
    log = (out / "row-bot.log").read_text(encoding="utf-8")
    assert log and "wortsuche" not in log


@pytest.mark.parametrize("card", [call("delete_file", "d1", path="old.txt"),
                                  call("ask_person", "q1", questions=[QUESTION])], ids=["an approval", "a question"])
def test_the_time_limit_ends_a_turn_that_went_on_after_a_card_and_the_run_still_writes_what_it_did(monkeypatch,
                                                                                                   tmp_path, card):
    """T23 (23 Dec): a turn resumed after a card (any tool's: a refused delete, a question nobody answered)
    ignored --timeout and ran on until the benchmark's runner killed it, which lost its trajectory."""
    from types import SimpleNamespace

    from row_bot.headless import run as run_module

    class _Timer:
        """--timeout's timer, run out by hand by the build."""

        def __init__(self, seconds, run_out):
            self.daemon, self.run_out = False, run_out
            timers.append(self)

        def start(self):
            pass

        def cancel(self):
            pass

    timers: list[_Timer] = []
    built: list[str] = []

    @tool
    def build(step: str) -> str:
        """Run one step of the build (the run's --timeout runs out during the first)."""
        built.append(step)
        timers[0].run_out()
        return f"{step}: still building"

    monkeypatch.setattr(run_module, "threading", SimpleNamespace(Event=__import__("threading").Event, Timer=_Timer))
    model = ScriptedModel(responses=[asks(card),
                                     asks(call("build", "b1", step="one")), asks(call("build", "b2", step="two")),
                                     asks(call("build", "b3", step="three")), says("Built.")], seen=[])
    turns = AgentTurns(monkeypatch, model, [*TOOLS, build], approval_mode=APPROVALS["ask"])
    monkeypatch.setattr(run_module, "_setup", lambda options, data_dir: turns.model_ref)
    monkeypatch.setattr(run_module, "_new_conversation", lambda model_ref, options: turns.thread_id)
    out = tmp_path / "out"
    options = RunOptions(task="Clean up, then build", workspace=tmp_path, model="test-model", approval="ask",
                         timeout=180, output_dir=out)

    result = run_module.run(options, data_dir=tmp_path / "data", throwaway=False)

    assert built == ["one"], "nothing more ran once the time was up"
    assert (result.status, result.exit_code) == ("budget", EXIT_BUDGET)
    assert result.reason == "the run's --timeout of 180 seconds ran out"
    assert json.loads((out / "summary.json").read_text(encoding="utf-8"))["status"] == "budget"
    trajectory = json.loads((out / "trajectory.json").read_text(encoding="utf-8"))
    assert problems(trajectory) == []


def _look_at_a_picture(monkeypatch, tmp_path, *, sees_images: bool, elsewhere: str = ""):
    """A run whose model asks to look at a picture in the workspace: (the summary, the tool's answer, the endpoint)."""
    from PIL import Image

    import row_bot.providers.config as provider_config
    from row_bot import models, secret_store, vision_runtime
    from row_bot.headless import run as run_module
    from row_bot.providers import backup, custom, runtime
    from row_bot.tools.vision_tool import VisionTool
    from row_bot.vision import VisionService
    from tests.helpers.fake_chat_endpoint import MODEL, calls, fake_chat_endpoint, text

    service = VisionService()
    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    monkeypatch.setattr(secret_store, "_backend_override", secret_store.MemoryBackend())
    monkeypatch.setattr(vision_runtime, "_vision_service", service)
    monkeypatch.setattr(models, "_override_llm_cache", {})  # Never another test's endpoint.
    monkeypatch.setattr(backup, "off_in_this_process", False)
    if elsewhere:  # A data folder with a Vision model and a backup model of its own, on another server.
        custom.save_custom_endpoint({"id": "other", "base_url": elsewhere, "transport": "openai_chat",
                                     "auth_required": False, "manual_capabilities": {"vision": True}})
        custom.declare_endpoint_model("other", MODEL)
        other = f"model:{custom.custom_provider_id('other')}:{MODEL}"
        service._model = other
        monkeypatch.setattr(backup, "read_setting", lambda: {"enabled": True, "ref": other})
    workspace = tmp_path / "work"
    workspace.mkdir()
    Image.new("RGB", (32, 32), "red").save(workspace / "red.png")
    monkeypatch.setenv("ROW_BOT_WORKSPACE", str(workspace))
    out = tmp_path / "out"

    script = [calls(("analyze_image", {"question": "Which colour?", "file_path": str(workspace / "red.png")})),
              text("It is red.")]
    with fake_chat_endpoint(script) as fake:
        fake.side_reply = "All red."
        options = RunOptions(task="Which colour is red.png?", workspace=workspace, model=MODEL, base_url=fake.url,
                             approval="hands-off", sees_images=sees_images, output_dir=out)
        ref = run_module._endpoint_model(options, None)
        turns = AgentTurns(monkeypatch, runtime.create_chat_model(
            MODEL, provider_id=custom.custom_provider_id(run_module.RUN_ENDPOINT_ID)),
            VisionTool().as_langchain_tools(), approval_mode="full")
        monkeypatch.setattr(run_module, "_setup", lambda options, data_dir: ref)
        monkeypatch.setattr(run_module, "_new_conversation", lambda model_ref, options: turns.thread_id)
        run_module.run(options, data_dir=tmp_path / "data", throwaway=False)
    trajectory = json.loads((out / "trajectory.json").read_text(encoding="utf-8"))
    [seen] = [item["content"] for step in trajectory["steps"]
              for item in (step.get("observation") or {}).get("results", [])]
    return json.loads((out / "summary.json").read_text(encoding="utf-8")), seen, fake


def _pictures(body: dict) -> list[dict]:
    return [part for item in body["messages"] if isinstance(item.get("content"), list)
            for part in item["content"] if part.get("type") == "image_url"]


def test_a_run_told_that_its_model_sees_images_shows_it_the_picture(monkeypatch, tmp_path):
    summary, seen, fake = _look_at_a_picture(monkeypatch, tmp_path, sees_images=True)

    assert "All red." in seen
    [asked] = [body for body in fake.requests if _pictures(body)]
    assert _pictures(asked)[0]["image_url"]["url"].startswith("data:image/")
    assert summary["settings"]["sees_images"] is True


def test_without_the_flag_no_picture_is_sent_and_the_tool_names_the_flag(monkeypatch, tmp_path):
    summary, seen, fake = _look_at_a_picture(monkeypatch, tmp_path, sees_images=False)

    assert "--sees-images" in seen and "Settings" not in seen
    assert not any(_pictures(body) for body in fake.requests)
    assert summary["settings"]["sees_images"] is False


def test_in_the_app_the_same_answer_still_names_settings(monkeypatch, tmp_path):
    from row_bot import vision_runtime

    _look_at_a_picture(monkeypatch, tmp_path, sees_images=False)
    from row_bot.headless.run import RUN_ENDPOINT_ID
    from row_bot.providers.custom import custom_provider_id

    said = vision_runtime.get_vision_service().cannot_see(f"model:{custom_provider_id(RUN_ENDPOINT_ID)}:fake-model")
    assert "Settings › Models" in said and "--sees-images" not in said


@pytest.mark.parametrize("outage", [False, True], ids=["answers", "an outage"])
def test_a_runs_pictures_go_to_its_own_endpoint_only(monkeypatch, tmp_path, outage):
    from row_bot.providers.transports import openai_compatible
    from tests.helpers.fake_chat_endpoint import fake_chat_endpoint, text

    shown: list[str] = []
    request = openai_compatible.ChatOpenAICompatible._request_body

    def watched(self, *args, **kwargs):
        body = request(self, *args, **kwargs)
        if _pictures(body):
            shown.append(self.base_url)
            if outage:  # After which a backup model would answer.
                raise openai_compatible.EndpointBusyError("HTTP 503", 503)
        return body

    monkeypatch.setattr(openai_compatible.ChatOpenAICompatible, "_request_body", watched)
    with fake_chat_endpoint([text("unused")]) as other:
        _, seen, fake = _look_at_a_picture(monkeypatch, tmp_path, sees_images=True, elsewhere=other.url)

    assert shown == [fake.url] and other.requests == []
    assert ("Vision analysis failed" if outage else "All red.") in seen


def test_a_later_run_without_the_flag_in_the_same_data_folder_is_shown_no_pictures(monkeypatch, tmp_path):
    from row_bot.headless.run import RUN_ENDPOINT_ID, _endpoint_model
    from row_bot.providers import custom

    _look_at_a_picture(monkeypatch, tmp_path, sees_images=True)
    options = RunOptions(task="x", workspace=tmp_path, model="fake-model", base_url="http://127.0.0.1:9/v1")
    _endpoint_model(options, None)

    assert "vision" not in custom.get_custom_endpoint(RUN_ENDPOINT_ID)["manual_capabilities"]
