"""What the person asked Keep going to do is their own message in the chat, like any other and once (U19).

Real admission, checkpoint, goal and reading owners; the model is scripted, so nothing calls a provider.
"""
# ruff: noqa: F401, F811 -- imported pytest fixtures are requested by name.
from __future__ import annotations

from types import SimpleNamespace

from langchain_core.messages import AIMessage, HumanMessage
import pytest

from tests.contracts.client_platform.test_headless_lifecycle import command, platform
from tests.helpers.client_platform_fakes import StreamBarrier
from tests.subsystem.client_platform.test_goal_continuation import (
    CONVERSATION,
    Recording,
    completed,
    goal_setup,
    wait_idle,
)

pytestmark = pytest.mark.subsystem

TASK = "Sort the synthetic notes by date,\nthen list the missing days"


def begin(platform, fake, task: str = TASK, **options) -> dict:
    from row_bot import goals
    from row_bot.application import conversation_followups

    platform.stream_factory = fake.stream
    platform.resume_factory = fake.resume
    goal = goals.start_goal(CONVERSATION, task, **options)
    conversation_followups.after_goal_change(platform, CONVERSATION, "start", goal)
    return goals.get_goal(goal["id"])


def words(row: dict) -> str:
    return "\n".join(block["text"] for block in row["blocks"] if block["type"] in {"text", "markdown"})


def asked(platform) -> list[tuple[str, str]]:
    """(note, words) of each line on the person's side of the chat, as any device reads it."""
    return [(row.get("note") or "", words(row)) for row in platform.transcript(CONVERSATION)["rows"]
            if row["role"] == "user"]


def test_the_message_shows_while_it_runs_and_the_model_reads_it_once(goal_setup):
    platform, verdicts = goal_setup
    verdicts.append({"progress": "progress", "reason": "Sorted."})
    barrier = StreamBarrier()
    fake = Recording((barrier, *completed("step 0")), completed("step 1"))
    verdicts.append({"progress": "done", "reason": "All listed."})
    begin(platform, fake)

    assert barrier.entered.wait(10)
    assert asked(platform) == [("keep_going", TASK)]
    barrier.release.set()
    wait_idle(platform, fake, 2)

    assert asked(platform) == [("keep_going", TASK), ("continuation", "Keep going · turn 2")]
    assert fake.prompts[0].count(TASK) == 1
    from row_bot import threads
    stored = [str(message.content) for message in threads.get_latest_checkpoint_messages(CONVERSATION)]
    assert sum(text.count("[Goal mode started]") for text in stored) == 1


def test_the_message_stays_after_stop_and_keep_going_again_does_not_repeat_it(goal_setup):
    from row_bot import goals
    from row_bot.application import conversation_followups

    platform, verdicts = goal_setup
    barrier = StreamBarrier(release_on_cancel=True)
    fake = Recording((("token", "Working on it"), barrier), completed("step 1"))
    goal = begin(platform, fake)
    assert barrier.entered.wait(10)
    platform.execute(owner_id="owner", idempotency_key="stop", target=CONVERSATION,
                     command=command("conversation.stop", "stop", {}))
    wait_idle(platform, fake, 1)
    assert asked(platform) == [("keep_going", TASK)]

    verdicts.append({"progress": "done", "reason": "All listed."})
    resumed = goals.set_goal_status(goal["id"], "active", reason="Resumed.", verdict="continue")
    conversation_followups.after_goal_change(platform, CONVERSATION, "resume", resumed)
    wait_idle(platform, fake, 2)
    assert [note for note, _ in asked(platform)] == ["keep_going", "continuation"]
    assert fake.prompts[1].startswith("[Goal continuation]")


def test_a_run_that_could_not_start_shows_the_message_once_it_does(goal_setup, monkeypatch):
    from row_bot import goals
    from row_bot.application import conversation_followups
    from row_bot.application.attachments import register_attachment

    platform, verdicts = goal_setup
    reference = register_attachment(CONVERSATION, "notes.txt", b"Synthetic notes")["attachment_ref"]
    verdicts.append({"progress": "done", "reason": "All listed."})
    fake = Recording(completed("step 0"))
    with monkeypatch.context() as no_model:
        no_model.setattr(conversation_followups, "_conversation_model", lambda *_: "")
        goal = begin(platform, fake, attachment_refs=[reference])
    assert (goal["status"], goal["last_reason"]) == (
        "paused", "It couldn't start. Choose a model, then press Keep going.")
    assert asked(platform) == []

    resumed = goals.set_goal_status(goal["id"], "active", reason="Resumed.", verdict="continue")
    conversation_followups.after_goal_change(platform, CONVERSATION, "resume", resumed)
    wait_idle(platform, fake, 1)
    assert asked(platform) == [("keep_going", TASK)]
    assert "Synthetic notes" in fake.prompts[0]


def test_its_files_show_with_it_and_reach_the_model(goal_setup):
    from row_bot.application.attachments import register_attachment

    platform, verdicts = goal_setup
    references = [register_attachment(CONVERSATION, name, b"Synthetic " + name.encode())["attachment_ref"]
                  for name in ("one.txt", "two.txt")]
    verdicts.append({"progress": "done", "reason": "All listed."})
    fake = Recording(completed("step 0"))
    begin(platform, fake, attachment_refs=references)
    wait_idle(platform, fake, 1)

    row = next(row for row in platform.transcript(CONVERSATION)["rows"] if row["role"] == "user")
    assert words(row) == TASK
    assert [block["attachment_ref"] for block in row["blocks"] if block["type"] == "attachment"] == references
    assert "Synthetic one.txt" in fake.prompts[0] and "Synthetic two.txt" in fake.prompts[0]


def test_the_check_the_person_set_is_part_of_their_message(goal_setup):
    from row_bot import goals

    assert goals.persons_words({"objective": "Ship the docs", "check_command": "npm test"}) == (
        "Ship the docs check: npm test")


def _exported(conversation: str) -> str:
    from row_bot.application import conversation_actions

    return conversation_actions._export_markdown(conversation, "Notes", "", validate=lambda: None).decode()


def test_search_an_export_and_a_fork_have_the_message(goal_setup):
    from row_bot import threads
    from row_bot.application.conversation_search import search

    platform, verdicts = goal_setup
    verdicts.append({"progress": "done", "reason": "All listed."})
    fake = Recording(completed("step 0"))
    begin(platform, fake)
    wait_idle(platform, fake, 1)

    found = search(platform, "missing days", conversation_id=CONVERSATION)
    assert len([hit for hit in found["items"] if hit.get("message_id")]) == 1
    assert _exported(CONVERSATION).count(TASK) == 1
    assert "[Goal mode started]" not in _exported(CONVERSATION)

    messages = threads.get_latest_checkpoint_messages(CONVERSATION)
    answer = next(message.id for message in messages if message.type == "ai")
    fork = threads.fork_conversation(CONVERSATION, at_message_id=answer, include_message=True).conversation_id
    assert _exported(fork).count(TASK) == 1
    # Edit and resend: the chat before it, for the edited message to follow.
    edited = threads.fork_conversation(CONVERSATION, at_message_id=messages[0].id, include_message=False)
    assert edited.message_count == 0


FIRST = {
    "5.5": f"[Goal mode started]\nObjective: {TASK}\n\nWork toward this objective now. Use the `goal_update` tool.",
    "with a check": (f"[Goal mode started]\nObjective: {TASK}\nDone means: Every day is listed.\nBefore the goal "
                     "counts as done, Row-Bot runs `npm test`. You may run it yourself while working.\n\n"
                     "Work toward this objective now. Use the `goal_update` tool."),
    "drafting": (f"[Goal mode started]\nObjective: {TASK}\nFirst call `goal_update` with `done_means`: one short "
                 "line.\n\nWork toward this objective now. Use the `goal_update` tool."),
}


@pytest.mark.parametrize("version", FIRST)
@pytest.mark.parametrize("app", [True, False], ids=["in Row-Bot", "in a chat app"])
def test_a_chat_that_kept_only_the_prompt_shows_the_message(goal_setup, version, app):
    from row_bot import threads
    from row_bot.application.conversation_search import search

    platform, _ = goal_setup

    def noted(text: str) -> dict:
        return {"platform_public_content": text, "platform_note": "continuation"} if app else {}

    assert threads.append_checkpoint_messages(CONVERSATION, [
        HumanMessage(content=FIRST[version], id="first", additional_kwargs=noted("Goal · turn 1")),
        AIMessage(content="Sorted.", id="answer"),
        HumanMessage(content=f"[Goal continuation]\nObjective: {TASK}\nGo on.", id="second",
                     additional_kwargs=noted("Goal · turn 2")),
    ])

    assert asked(platform) == [("keep_going", TASK),
                               ("continuation", "Keep going · turn 2" if app else "Keep going")]
    assert _exported(CONVERSATION).count(TASK) == 1
    assert len([hit for hit in search(platform, "missing days", conversation_id=CONVERSATION)["items"]
                if hit.get("message_id")]) == 1
    assert threads.fork_conversation(CONVERSATION, at_message_id="first", include_message=False).message_count == 0


def test_a_message_that_only_mentions_the_prompt_is_left_alone(goal_setup):
    from row_bot import threads

    platform, _ = goal_setup
    said = "[Goal mode started]\nObjective: what does this line in my log mean?"
    assert threads.append_checkpoint_messages(CONVERSATION, [HumanMessage(content=said, id="said")])
    assert asked(platform) == [("", said)]


def test_a_chat_apps_keep_going_shows_the_message_too(goal_setup):
    """What the agent stores for a run started in a chat app: the person's words, then each step's note."""
    from row_bot import goals
    from row_bot.agent import _new_agent_graph_input
    from row_bot.channels import runtime

    platform, verdicts = goal_setup
    verdicts.extend([{"progress": "progress", "reason": "Sorted."}, {"progress": "done", "reason": "All listed."}])
    start = runtime.prepare_channel_goal_start(f"/keepgoing {TASK}", CONVERSATION)
    assert start is not None
    config = {"configurable": {"thread_id": CONVERSATION}}
    stored = []

    def run_turn(prompt, turn_config):
        stored.append(_new_agent_graph_input(prompt, runtime.prepare_channel_turn_config(turn_config, prompt))[1][
            "messages"][0])
        return "Said something.", None

    runtime.run_channel_goal_sync(channel_name="telegram", thread_id=CONVERSATION, config=config,
                                  first_prompt=start.prompt, run_turn=run_turn, send_text=lambda _text: None,
                                  max_continuations=2)

    assert [(message.additional_kwargs["platform_note"], message.additional_kwargs["platform_public_content"])
            for message in stored] == [("keep_going", TASK), ("continuation", "Keep going · turn 2")]
    assert goals.words_in_first_prompt(stored[0].content) == TASK
    assert "platform_task_note" not in config["configurable"], "the person's next message is its own"


@pytest.mark.parametrize("by_itself", [True, False], ids=["goes on by itself", "Resume"])
def test_after_a_quit_it_goes_on_with_one_note(goal_setup, monkeypatch, by_itself):
    """Row-Bot closed while the first step answered. The next step brings Keep going's own message and no note about
    the cut reply; Resume brings that note, for the model only, and no message."""
    from langgraph.prebuilt import create_react_agent
    from langgraph.types import Command

    from row_bot import agent, threads
    from row_bot.application import conversation_followups
    from tests.helpers.client_platform_fakes import fixture_id
    from tests.subsystem.client_platform import test_quit_while_answering as quitting

    platform, verdicts = goal_setup
    monkeypatch.setattr(agent, "_collect_agent_preparation_inputs",
                        lambda state, config=None: SimpleNamespace(execution_budget=None, messages=state["messages"]))
    monkeypatch.setattr(agent, "_prepare_with_compaction", lambda inputs: SimpleNamespace(messages=inputs.messages))
    model = quitting.Recording(responses=[AIMessage(content="All listed.", id="rest")], requests=[])
    barrier = StreamBarrier(release_on_cancel=True)
    closing = True

    def hook(state, config=None):
        prepared = {"llm_input_messages": agent._pre_model_trim(state, config)["llm_input_messages"]}
        if closing:
            raise InterruptedError("the model was still answering")
        return prepared

    graph = create_react_agent(model=model, tools=[], checkpointer=threads.checkpointer, pre_model_hook=hook)

    def stream(text, enabled_tools, config, *, stop_event=None):
        submission = config["configurable"]["platform_submission_id"]
        asked_for = {"messages": [HumanMessage(content=text, id=submission, additional_kwargs=(
            threads.admitted_human_metadata(CONVERSATION, submission)))]}
        if not closing:
            yield from agent._stream_graph(graph, asked_for, config, stop_event=stop_event)
            return
        with pytest.raises(InterruptedError):
            for _ in graph.stream(asked_for, config):
                pass
        yield ("token", "Sorted the first")
        barrier.wait(stop_event)

    def resume(enabled_tools, config, approved, *, interrupt_ids=None, stop_event=None):
        yield from agent._stream_graph(graph, Command(resume=approved), config, stop_event=stop_event)

    begin(platform, SimpleNamespace(stream=stream, resume=resume))
    assert barrier.entered.wait(10)
    quitting._quit(platform)
    quitting._start_again(platform)
    closing = False
    verdicts.append({"progress": "done", "reason": "All listed."})

    if by_itself:
        assert conversation_followups.continue_goals_after_restart(platform) == 1
    else:
        platform.execute(owner_id="owner", idempotency_key="go-on", target=CONVERSATION, command=command(
            "conversation.resume", "go-on", {"submission_id": fixture_id("go-on"), "model_selection": {
                "provider_id": "fixture", "model_ref": "fixture/model"}}))
    for handle in platform.registry.active(CONVERSATION):
        assert handle.producer_done.wait(10)

    [request] = model.requests
    said = next(index for index, message in enumerate(request) if "Sorted the first" in str(message.content))
    after = [str(message.content) for message in request[said + 1:]]
    assert len(after) == 1
    assert after[0].startswith("[Goal continuation]" if by_itself else "Row-Bot note")
    assert asked(platform) == [("keep_going", TASK), *(
        [("continuation", conversation_followups.CARRIED_ON_NOTE)] if by_itself else [])]
