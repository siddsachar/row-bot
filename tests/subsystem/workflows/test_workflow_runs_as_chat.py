"""A workflow runs as a chat turn in its own conversation (F31).

Real admission, checkpoint, approval and run owners; the model is scripted, so
nothing calls a provider and nothing is posted or sent.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from contextlib import closing

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from tests.contracts.client_platform.test_headless_lifecycle import command, platform  # noqa: F401
from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream, fixture_id

pytestmark = pytest.mark.subsystem

POST_TEXT = "Row-Bot 5.3 runs a browser beside your chat. You watch it work and take over any time. https://row-bot.ai"
POST_LINK = "https://x.com/row_bot_ai/status/2114329103603990962"
X_POST = {
    "__interrupt_id": "x-post-1", "tool": "x_post", "label": "Post to X as @row_bot_ai",
    "question": "Post to X as @row_bot_ai?", "description": "Post to X as @row_bot_ai",
    "args": {"account": "@row_bot_ai", "action": "post", "text": POST_TEXT},
    "x_post": {"account_id": "2047775631836844032", "username": "row_bot_ai", "name": "Row-Bot",
               "action": "post", "text": POST_TEXT, "target_id": "", "target_url": "", "media": []},
}


class Recording(ScriptedAgentStream):
    """Keeps each turn's message and the tools it was given."""

    def __init__(self, *scripts) -> None:
        super().__init__(*scripts)
        self.prompts: list[str] = []
        self.tools: list[list[str]] = []

    def stream(self, text, enabled_tools, config, *, stop_event=None):
        self.prompts.append(text)
        self.tools.append(list(enabled_tools))
        yield from super().stream(text, enabled_tools, config, stop_event=stop_event)


def reply(text: str, *before):
    native_id = fixture_id(text + ":assistant")
    return (*before, CheckpointCommit((AIMessage(content=text, id=native_id),), native_id), ("done", text))


def posted(label: str = "posted", approval: str = "", link: str = POST_LINK):
    """A turn whose x_post call went through: its call, X's answer and the reply, as the chat saves them;
    ``approval`` is the line an approved call's result opens with."""
    call_id = fixture_id(label + ":call")
    call = AIMessage(content="", id=fixture_id(label + ":call-message"),
                     tool_calls=[{"name": "x_post", "args": {"account": "@row_bot_ai", "text": POST_TEXT},
                                  "id": call_id}])
    result = ToolMessage(content=f"{approval}Posted on X as @row_bot_ai: {link}", name="x_post",
                         tool_call_id=call_id, id=fixture_id(label + ":result"))
    final = AIMessage(content="Posted.", id=fixture_id(label + ":assistant"))
    return (CheckpointCommit((call, result, final), final.id), ("done", "Posted."))


@pytest.fixture
def workflows(platform, monkeypatch):  # noqa: F811
    from row_bot import tasks
    from row_bot.application import client_platform, conversation_followups
    from row_bot.tools import x_tool  # noqa: F401  (registers X, whose post is an outside action)

    monkeypatch.setattr(client_platform, "client_platform_service", platform)
    monkeypatch.setattr(tasks, "_deliver_to_channels", lambda task, text, **_: ("", ""))
    for key in list(conversation_followups._PENDING):
        conversation_followups._PENDING.pop(key, None)
    return tasks


def create(tasks, *messages: str, name: str = "Daily X") -> dict:
    task_id = tasks.create_task(name, prompts=list(messages or ["Draft today's post for @row_bot_ai and post it."]),
                                channels=[], apply_default_skills=False)
    return tasks.get_task(task_id)


def run(tasks, platform, fake, task: dict, **options) -> dict:  # noqa: F811
    from row_bot import threads
    from row_bot.tools import registry as tool_registry
    platform.stream_factory = fake.stream
    platform.resume_factory = fake.resume
    thread_id = tasks._prepare_task_thread(tasks.get_task(task["id"]))
    with sqlite3.connect(threads.DB_PATH) as connection:  # The model the conversation runs on.
        connection.execute("UPDATE thread_meta SET model_override='fixture/model' WHERE thread_id=?", (thread_id,))
    tasks.run_task_background(task["id"], thread_id, [t.name for t in tool_registry.get_enabled_tools()],
                              **options)
    settle(platform, thread_id)
    return latest(tasks, task["id"])


def settle(platform, thread_id: str) -> None:  # noqa: F811
    """Wait until the run's turns are over: it has ended, or it waits on a card."""
    from row_bot import tasks
    from row_bot.application.client_platform import settle_background
    for _ in range(400):
        run = tasks.active_run_for_conversation(thread_id)
        if not platform.registry.active(thread_id) and (run is None or run["status"] == "waiting"):
            break
        threading.Event().wait(0.025)
    assert settle_background(10)


def latest(tasks, task_id: str) -> dict:
    return tasks.get_run_history(task_id, limit=1)[0]


def resolve(platform, approval_id: str, decision: str, label: str):  # noqa: F811
    receipt = platform.execute(owner_id="owner", idempotency_key=label, target=approval_id,
                               command=command("approval.resolve", label, {"decision": decision}))
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)


def pending_approval(tasks, thread_id: str) -> str:
    conn = tasks._get_conn()
    try:
        row = conn.execute("SELECT id FROM approval_requests WHERE source_thread_id=? AND status='pending'",
                           (thread_id,)).fetchone()
    finally:
        conn.close()
    assert row is not None, "the turn waits on its card"
    return str(row[0])


def test_a_run_is_a_turn_in_the_workflows_own_conversation_with_every_chat_tool(workflows, platform):  # noqa: F811
    from row_bot.tools import registry as tool_registry
    fake = Recording(reply("Here is today's research."), reply("A second report."))
    task = create(workflows, "Summarise what's new on {{date}}.")

    first = run(workflows, platform, fake, task)
    second = run(workflows, platform, fake, workflows.get_task(task["id"]))

    assert first["thread_id"] == second["thread_id"], "one conversation, a new turn each run"
    assert fake.tools[0] == [t.name for t in tool_registry.get_enabled_tools()], "the same tools as a chat"
    assert "{{date}}" not in fake.prompts[0]
    assert (second["status"], second["notice"]) == ("completed", "A second report.")
    notes = [row["blocks"][0]["text"] for row in platform.snapshot(first["thread_id"])["rows"]
             if row.get("note") == "continuation"]
    assert len(notes) == 2 and all(note.startswith("Run · ") for note in notes)


def test_a_runs_notice_quotes_its_answer_not_the_line_it_opened_with(workflows, platform):  # noqa: F811
    """G19: the finish toast quoted "I'll help you review … Let me check your plan" instead of the answer."""
    opening = "I'll help you review your Spanish plan. Let me check spanish-plan.md."
    answer = "You have three weeks left: verbs, food words, then a review week."
    fake = Recording(reply(f"{opening}\n\n{answer}", ("token", opening),
                           ("tool_done", {"name": "workspace_read_file", "result": "Week 1…"}), ("token", answer)))
    task = create(workflows, "Review my Spanish plan.", name="Spanish Review")

    done = run(workflows, platform, fake, task)

    assert (done["status"], done["notice"]) == ("completed", answer)


def _inbox_run(*steps):
    """An inbox run (F4): it opens with a progress line, reads a file, then writes *steps* (words, or keeping its
    notes for the next run)."""
    from row_bot.agent import ToolCallPayload
    read = ToolCallPayload("Read file", raw_name="workspace_read_file", call_id="read-1")
    keep = ToolCallPayload("Update workflow", raw_name="task_update", call_id="notes-1")
    events = []
    for step in steps:
        events += ([("tool_call", keep), ("tool_done", {"tool_call_id": "notes-1", "name": "Update workflow"})]
                   if step is KEEP else [("token", step)])
    words = [step for step in steps if step is not KEEP]
    return Recording(reply("\n\n".join([INBOX_OPENING, *words]), ("token", INBOX_OPENING), ("tool_call", read),
                           ("tool_done", {"tool_call_id": "read-1", "name": "Read file"}), *events))


KEEP = object()  # The run keeps its notes for the next run (task_update).
INBOX_OPENING = "Let me take a look at what's in the inbox."
INBOX_ANSWER = "Reply to Maya: thanks for waiting, I'm checking order 1042 now."


def test_a_runs_channels_get_its_answer_not_the_lines_it_worked_through(workflows, platform, monkeypatch):  # noqa: F811
    """F4: the delivered message opened with "Let me take a look at what's in the inbox." and each step's line.
    Told to keep its notes first and end with its result, the run's notice is that result."""
    notes = "Keeping the notes for the next run."  # Live tokens carry no break between steps.
    delivered: list[str] = []
    monkeypatch.setattr(workflows, "_deliver_to_channels", lambda task, text, **_: (delivered.append(text), ("", ""))[1])
    task = create(workflows, "Draft replies to the inbox.", name="Email replies")

    done = run(workflows, platform, _inbox_run(notes, KEEP, INBOX_ANSWER), task)

    assert (done["status"], done["notice"]) == ("completed", INBOX_ANSWER)
    assert delivered == [f"Finished · nothing was posted or sent\n\n{notes}\n\n{INBOX_ANSWER}"]


def test_a_run_that_keeps_its_notes_after_its_answer_is_noticed_by_what_it_wrote_last(workflows, platform):  # noqa: F811
    """The trade-off of the rule: a run that still writes its answer before keeping its notes (F4's order) and a
    line after them is noticed by that line, what it wrote last; it's told the other order."""
    notes = "Notes for the next run are updated."
    task = create(workflows, "Draft replies to the inbox.", name="Email replies")

    done = run(workflows, platform, _inbox_run(INBOX_ANSWER, KEEP, notes), task)

    assert (done["status"], done["notice"]) == ("completed", notes)


def test_a_run_that_keeps_its_notes_after_its_answer_and_stops_is_noticed_by_its_answer(workflows, platform):  # noqa: F811
    task = create(workflows, "Draft replies to the inbox.", name="Email replies")

    done = run(workflows, platform, _inbox_run(INBOX_ANSWER, KEEP), task)

    assert (done["status"], done["notice"]) == ("completed", INBOX_ANSWER)


VERIFIED = "Verified. The file is correct. Now I'll update the task notes for the next run."


def _receipts_run(*before_check):
    """A receipts run as the launch clips saw it (14 Dec): it saves the CSV, says what it found, reads the file
    back, says it's right and that it will keep its notes, then keeps them and stops."""
    from row_bot.agent import ToolCallPayload
    write = ToolCallPayload("Write file", raw_name="workspace_write_file", call_id="write-1")
    check = ToolCallPayload("Read file", raw_name="workspace_read_file", call_id="read-1")
    keep = ToolCallPayload("Update workflow", raw_name="task_update", call_id="notes-1")
    call = AIMessage(content="", id=fixture_id("receipts:call"), tool_calls=[
        {"name": "workspace_write_file", "args": {"file_path": "receipts-2026-12.csv"}, "id": "write-1"}])
    saved = ToolMessage(content="Saved receipts-2026-12.csv in the workspace (~/Row-Bot/receipts-2026-12.csv).",
                        name="workspace_write_file", tool_call_id="write-1", id=fixture_id("receipts:saved"))
    final = AIMessage(content=VERIFIED, id=fixture_id("receipts:assistant"))
    return (("tool_call", write), ("tool_done", {"tool_call_id": "write-1", "name": "Write file"}), *before_check,
            ("tool_call", check), ("tool_done", {"tool_call_id": "read-1", "name": "Read file"}), ("token", VERIFIED),
            ("tool_call", keep), ("tool_done", {"tool_call_id": "notes-1", "name": "Update workflow"}),
            CheckpointCommit((call, saved, final), final.id), ("done", VERIFIED))


def test_a_runs_notice_is_its_result_not_the_line_saying_it_will_keep_its_notes(workflows, platform):  # noqa: F811
    """Launch clips, 14 Dec: the "Nightly receipts" notice was "Verified. … Now I'll update the task notes for the
    next run.", the line before its notes, not what the run found."""
    result = "December total: 312.40 across 14 receipts, in receipts-2026-12.csv."
    fake = Recording(_receipts_run(("token", result)))
    task = create(workflows, "Total this month's receipts into a CSV.", name="Nightly receipts")

    done = run(workflows, platform, fake, task)

    assert (done["status"], done["notice"]) == ("completed", result)


def test_a_run_that_only_says_what_it_does_next_is_noticed_by_the_files_it_saved(workflows, platform):  # noqa: F811
    fake = Recording(_receipts_run())
    task = create(workflows, "Total this month's receipts into a CSV.", name="Nightly receipts")

    done = run(workflows, platform, fake, task)

    assert (done["status"], done["notice"]) == ("completed", "Finished: saved receipts-2026-12.csv.")


@pytest.mark.parametrize("progress,result,notice", [
    # Both "Nightly receipts" runs in the launch clips (14 Dec).
    (VERIFIED, "Added 3 new receipts; your December total so far is **$52.10**.",
     "Added 3 new receipts; your December total so far is $52.10."),
    ("Updating the task notes for the next run.", "Added 3 new receipts; your December total so far is **$52.10**.",
     "Added 3 new receipts; your December total so far is $52.10."),
    ("", "Added 3 new receipts; your December total so far is $52.10.",  # As it's told: notes, then the result.
     "Added 3 new receipts; your December total so far is $52.10."),
    ("Geprüft. Jetzt halte ich die Notizen für den nächsten Lauf fest.",
     "3 neue Belege; deine Dezember-Summe liegt bei 52,10 $.", "3 neue Belege; deine Dezember-Summe liegt bei 52,10 $."),
])
def test_a_runs_notice_is_the_result_it_writes_after_keeping_its_notes(  # noqa: F811
        workflows, platform, progress, result, notice):  # noqa: F811
    """A run said what it would do next with its task_update call and wrote the result after it: the notice is
    that result, whatever the words."""
    from row_bot.agent import ToolCallPayload
    keep = ToolCallPayload("Update workflow", raw_name="task_update", call_id="notes-1")
    call = AIMessage(content=progress, id=fixture_id("receipts:notes"), tool_calls=[
        {"name": "task_update", "args": {"notes": "Receipts up to 14 Dec."}, "id": "notes-1"}])
    kept = ToolMessage(content="Updated task. Notes: 22 characters kept", name="task_update",
                       tool_call_id="notes-1", id=fixture_id("receipts:kept"))
    final = AIMessage(content=result, id=fixture_id("receipts:result"))
    fake = Recording(((("token", progress),) if progress else ()) + (("tool_call", keep),
                      ("tool_done", {"tool_call_id": "notes-1", "name": "Update workflow"}), ("token", result),
                      CheckpointCommit((call, kept, final), final.id), ("done", result)))
    task = create(workflows, "Total this month's receipts into a CSV.", name="Nightly receipts")

    done = run(workflows, platform, fake, task)

    assert (done["status"], done["notice"]) == ("completed", notice)


def test_a_result_after_the_notes_that_mentions_what_comes_next_is_still_the_notice(workflows, platform):  # noqa: F811
    """qwen3.8:27b, 15 Dec: an inbox run saved replies.md, kept its notes, then wrote its result, which ends on a
    drafted reply that says "I'll send"; its notice was "Finished: saved replies.md.", not that result."""
    from row_bot.agent import ToolCallPayload
    result = ("Done — I drafted short replies to both inbox emails and saved them in replies.md.\n\n- **Maya (Order "
              "1042):** told her I'm locating it.\n- **Tom (Invoice copy):** Confirmed I'll send last month's invoice.")
    write = ToolCallPayload("Write file", raw_name="workspace_write_file", call_id="write-1")
    keep = ToolCallPayload("Update workflow", raw_name="task_update", call_id="notes-1")
    call = AIMessage(content="", id=fixture_id("inbox:call"), tool_calls=[
        {"name": "workspace_write_file", "args": {"file_path": "replies.md"}, "id": "write-1"}])
    saved = ToolMessage(content="Saved replies.md in the workspace (~/Row-Bot/replies.md).",
                        name="workspace_write_file", tool_call_id="write-1", id=fixture_id("inbox:saved"))
    final = AIMessage(content=result, id=fixture_id("inbox:result"))
    fake = Recording((("tool_call", write), ("tool_done", {"tool_call_id": "write-1", "name": "Write file"}),
                      ("tool_call", keep), ("tool_done", {"tool_call_id": "notes-1", "name": "Update workflow"}),
                      ("token", result), CheckpointCommit((call, saved, final), final.id), ("done", result)))
    task = create(workflows, "Draft replies to the inbox.", name="Email replies")

    done = run(workflows, platform, fake, task)

    assert (done["status"], done["notice"]) == (
        "completed", "Done — I drafted short replies to both inbox emails and saved them in replies.md.")


@pytest.mark.parametrize("heading", ["## Meetings & schedule", "**Meetings & schedule**"])
def test_a_runs_notice_skips_an_answer_that_opens_with_a_heading(workflows, platform, heading):  # noqa: F811
    """A3: a morning brief's notice said only "Meetings & schedule", its first section's title."""
    said = "Two meetings today: design review at 10, then the 1:1 at 3."
    fake = Recording(reply(f"{heading}\n\n{said}\n\n## Weather\n\nSunny.", ("token", f"{heading}\n\n{said}")))
    task = create(workflows, "Brief me on my day.", name="Morning brief")

    done = run(workflows, platform, fake, task)

    assert (done["status"], done["notice"]) == ("completed", said)


@pytest.mark.parametrize(("answer", "notice"), [
    # qwen3.8:27b, 15 Dec: the total was after the table, and the notice stopped at the colon.
    ("Done — I added all three receipts to receipts-2026-12.csv:\n\n| Date | Shop | Amount |\n|------|------|------|\n"
     "| Dec 3 | Green Leaf Grocer | 10.60 |\n\nYour December total so far: **35.50**.",
     "Done — I added all three receipts to receipts-2026-12.csv: Your December total so far: 35.50."),
    ("Saved the summary:\n\n## Totals\n\n```csv\nshop,amount\n```\n\n- **Spent:** 35.50 this month.",
     "Saved the summary: Spent: 35.50 this month."),
    ("Here's the table:\n\n| Shop | Amount |\n|---|---|\n| Corner Cafe | 8.40 |", "Here's the table:"),
    # qwen3.8:27b, 15 Dec: a bold last line is what was said, not a section's title; a bold line over a table is.
    ("Done. I created receipts-2026-12.csv with all of them:\n\n| Date | Amount |\n|---|---|\n| 3 Dec | 10.60 |\n\n"
     "**Your December total so far: 35.50**", "Done. I created receipts-2026-12.csv with all of them: Your December total "
     "so far: 35.50"),
    ("Done, all three:\n\n**receipts-2026-12.csv**\n| Date | Amount |\n|---|---|\n\n**Total: 35.50** across 3 receipts.",
     "Done, all three: Total: 35.50 across 3 receipts."),
])
def test_a_runs_notice_that_ends_with_a_colon_goes_on_with_its_next_line_of_prose(  # noqa: F811
        workflows, platform, answer, notice):  # noqa: F811
    fake = Recording(reply(answer, ("token", answer)))
    task = create(workflows, "Total this month's receipts into a CSV.", name="Nightly receipts")

    done = run(workflows, platform, fake, task)

    assert (done["status"], done["notice"]) == ("completed", notice)


@pytest.mark.parametrize(("answer", "notice"), [
    ("**Saturday 6 December**\n\n- **Meetings:** Nothing on the calendar today.\n- **Weather:** Sunny.",
     "Meetings: Nothing on the calendar today."),
    ("1. *Call* the bank about the __card__.\n2. Pay rent.", "Call the bank about the card."),
    ("* Renew the passport_photo order.", "Renew the passport_photo order."),
])
def test_a_runs_notice_is_plain_text_without_a_list_marker_or_emphasis(workflows, platform, answer, notice):  # noqa: F811
    """5.4.1 real-user test R6: the brief's notice read "- **Meetings:** Nothing…", marks and all, in the digest."""
    fake = Recording(reply(answer, ("token", answer)))
    task = create(workflows, "Brief me on my day.", name="Morning brief")

    done = run(workflows, platform, fake, task)

    assert (done["status"], done["notice"]) == ("completed", notice)


@pytest.mark.parametrize("result", ["{link}", "{link}.", "done (see {link})"])
def test_an_outside_actions_link_keeps_the_brackets_in_its_address(workflows, platform, result):  # noqa: F811
    link = "https://en.wikipedia.org/wiki/ISBN_(identifier)"
    task = create(workflows)

    done = run(workflows, platform, Recording(posted(link=result.format(link=link))), task)

    assert json.loads(done["actions_json"])[0]["link"] == link


@pytest.mark.parametrize("fails", [False, True])
def test_a_turn_that_ends_at_once_still_says_what_the_run_did_and_is_never_tried_again(workflows, platform, monkeypatch,  # noqa: F811
                                                                                       fails):
    """The turn is over before the run's start has returned: what it posted is known, so a failure posts nothing twice."""
    turn = posted()
    fake = Recording((turn[0], ("error", "The provider closed the connection.")) if fails else turn)
    start = platform._start

    def ended_first(*args, **kwargs):
        receipt = start(*args, **kwargs)
        assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
        return receipt

    monkeypatch.setattr(platform, "_start", ended_first)

    done = run(workflows, platform, fake, create(workflows))

    assert done["status"] == ("failed" if fails else "completed")
    assert json.loads(done["actions_json"])[0]["link"] == POST_LINK
    assert len(fake.prompts) == 1


def test_a_post_asks_on_its_full_card_and_the_run_ends_with_the_posts_link(workflows, platform):  # noqa: F811
    fake = Recording((("interrupt", X_POST),), posted())
    task = create(workflows)
    waiting = run(workflows, platform, fake, task)
    assert waiting["status"] == "waiting"
    assert waiting["notice"], "the run says what it waits on"

    approval_id = pending_approval(workflows, waiting["thread_id"])
    card = platform.get_approval(approval_id)
    assert (card["x_post"]["username"], card["x_post"]["text"]) == ("row_bot_ai", POST_TEXT), \
        "the whole post and its account, never a cut line"

    resolve(platform, approval_id, "approve", "approve-post")
    settle(platform, waiting["thread_id"])
    done = latest(workflows, task["id"])
    assert done["status"] == "completed"
    assert done["notice"] == f"Posted on X as @row_bot_ai: {POST_LINK}"
    assert json.loads(done["actions_json"])[0]["link"] == POST_LINK


def test_an_approved_posts_run_says_what_went_out_not_how_it_was_approved(workflows, platform):  # noqa: F811
    """9 Nov: "Growth | X content finished: Approval: asked; approved by you. The reviewer asked you: …"."""
    approval = "Approval: asked; approved by you. The reviewer asked you: Only you can approve what goes out on X\n"
    fake = Recording((("interrupt", X_POST),), posted(approval=approval))
    task = create(workflows)
    waiting = run(workflows, platform, fake, task)
    resolve(platform, pending_approval(workflows, waiting["thread_id"]), "approve", "approve-post")
    settle(platform, waiting["thread_id"])

    assert latest(workflows, task["id"])["notice"] == f"Posted on X as @row_bot_ai: {POST_LINK}"


def test_saying_no_on_the_card_ends_the_run_as_denied(workflows, platform):  # noqa: F811
    fake = Recording((("interrupt", X_POST),), reply("Stopped.", ("tool_done", {
        "name": "x_post", "tool_call_id": "call-1", "content": "Action cancelled by user."})))
    task = create(workflows)
    waiting = run(workflows, platform, fake, task)
    resolve(platform, pending_approval(workflows, waiting["thread_id"]), "deny", "deny-post")
    settle(platform, waiting["thread_id"])
    done = latest(workflows, task["id"])
    assert done["status"] == "denied"
    assert done["notice"].startswith("You said no to “") and done["notice"].endswith("”, so it stopped there.")
    from row_bot import workflow_turns
    kept = workflow_turns.notes(task["id"])
    assert "the person said no to “" in kept and "Don't do it another way" in kept, "the next run knows"


def test_a_new_run_replaces_one_still_waiting_on_its_card(workflows, platform):  # noqa: F811
    fake = Recording((("interrupt", X_POST),), reply("Nothing new today."))
    task = create(workflows)
    waiting = run(workflows, platform, fake, task)
    approval_id = pending_approval(workflows, waiting["thread_id"])

    run(workflows, platform, fake, workflows.get_task(task["id"]))

    old = next(r for r in workflows.get_run_history(task["id"], limit=5) if r["id"] == waiting["id"])
    assert (old["status"], old["notice"]) == ("expired", "A newer run replaced it before it was approved.")
    assert platform.get_approval(approval_id)["status"] == "cancelled", "an old card can't post today"


def test_stop_ends_a_run_waiting_on_its_card(workflows, platform):  # noqa: F811
    fake = Recording((("interrupt", X_POST),), reply("Should never run"))
    task = create(workflows)
    waiting = run(workflows, platform, fake, task)
    assert workflows.stop_task(waiting["thread_id"]) is True
    stopped = workflows.get_run_history(task["id"], limit=1)[0]
    assert stopped["status"] == "stopped"
    assert len(fake.calls) == 1, "nothing runs after Stop"


def test_each_message_is_its_own_turn_in_order(workflows, platform):  # noqa: F811
    fake = Recording(reply("Found three creators."), reply("Wrote to the first."))
    task = create(workflows, "Find three creators.", "Draft a note to the first one.")
    done = run(workflows, platform, fake, task)
    assert fake.prompts[0].endswith("\n\n---\n\nFind three creators.")  # After the workflow's notes (G4).
    assert fake.prompts[1] == "Draft a note to the first one."
    assert (done["status"], done["steps_done"], done["steps_total"]) == ("completed", 2, 2)


def test_a_workflow_keeps_notes_its_next_run_reads_first(workflows, platform):  # noqa: F811
    """G4: a run keeps short notes with task_update(notes=...); the next run's first message carries them."""
    from row_bot.tools.task_tool import _task_update
    fake = Recording(reply("Checked the 5.3.0 release."), reply("Nothing new since."), reply("Posted."),
                     reply("Said what went out."))
    task = create(workflows, "Check what's new and post about it.", "Then say what you posted.")

    run(workflows, platform, fake, task)
    kept = _task_update(task["id"], notes="Release 5.3.0 checked 27 Oct. Last post ids: 2114329103603990962.")
    second = run(workflows, platform, fake, workflows.get_task(task["id"]))

    assert fake.prompts[0].startswith("This workflow has no notes from earlier runs yet.")
    assert f'task_update(task_id="{task["id"]}", notes=...)' in fake.prompts[0]
    assert kept.endswith("Notes: 65 characters kept for the next run")
    assert fake.prompts[2].startswith("Notes this workflow kept from its earlier runs:\nRelease 5.3.0 checked 27 Oct. "
                                      "Last post ids: 2114329103603990962.\n\n")
    assert fake.prompts[2].endswith("Check what's new and post about it.")
    assert second["status"] == "completed"
    notes = [row["blocks"][0]["text"] for row in platform.snapshot(second["thread_id"])["rows"]
             if row.get("note") == "continuation"]
    assert not any("Notes this workflow kept" in note for note in notes), "the chat shows the run, not its notes"


def test_workflow_notes_are_cut_to_their_limit_and_cleared_with_empty_text(workflows):
    from row_bot import workflow_turns
    from row_bot.tools.task_tool import _task_update
    task = create(workflows, "Check the release.")

    # 2,000 squeezed a workflow's notes into run-together words (R8): it holds 6,000.
    cut = _task_update(task["id"], notes="x" * 6_500)
    assert cut.endswith("Notes: 6,000 characters kept for the next run (cut to 6,000)")
    assert len(workflow_turns.notes(task["id"])) == workflow_turns.NOTES_LIMIT == 6_000
    assert _task_update(task["id"], notes="").endswith("Notes: cleared")
    assert workflow_turns.notes(task["id"]) == ""


def test_a_passing_failure_tries_again_but_never_after_something_went_out(workflows, platform, monkeypatch):  # noqa: F811
    from row_bot import workflow_turns
    monkeypatch.setattr(workflow_turns, "RETRY_WAITS", (0.0,))
    fake = Recording((("error", "The provider is busy."),), reply("Done on the second try."))
    done = run(workflows, platform, fake, create(workflows))
    assert (done["status"], len(fake.calls)) == ("completed", 2)

    fake = Recording((*posted("went-out")[:1], ("error", "The provider is busy.")),)
    done = run(workflows, platform, fake, create(workflows, name="Posts once"))
    assert done["status"] == "failed"
    assert len(fake.calls) == 1, "a turn that already posted is never run again"


def test_a_run_whose_model_isnt_signed_in_ends_at_once_in_plain_words(workflows, platform, monkeypatch):  # noqa: F811
    """Trying again can't help until the person signs in (N17: three tries over 2.5 minutes)."""
    from row_bot.providers import codex
    from row_bot.providers.runtime import require_signed_in

    monkeypatch.setattr(codex, "codex_runtime_available", lambda: False)

    class SignedOut(Recording):
        def stream(self, text, *_args, **_kwargs):
            self.prompts.append(text)
            require_signed_in("codex")
            yield

    fake = SignedOut()
    done = run(workflows, platform, fake, create(workflows))

    assert (done["status"], len(fake.prompts)) == ("failed", 1)
    assert done["notice"] == ("The run didn't finish: ChatGPT isn't signed in. Sign in again in Settings › Models, "
                              "then try again.")
    generation = platform.snapshot(done["thread_id"])["generation"]
    assert generation["failure_reason"] == "Sign in to ChatGPT again.", "a reload offers the sign-in, not Resume"


def test_a_run_waiting_to_try_again_says_so_in_its_chat_and_its_panel_until_it_does(  # noqa: F811
        workflows, platform, monkeypatch):
    from row_bot import workflow_turns
    from row_bot.application.client_platform import settle_background
    from row_bot.task_views import list_saved_tasks
    waiting: list = []
    monkeypatch.setattr(workflow_turns, "_later", lambda _seconds, act: waiting.append(act))
    task = create(workflows)
    fake = Recording((("error", "The provider is busy."),), reply("Done on the second try."))

    def settled() -> None:
        for handle in platform.registry.active(thread_id):
            assert handle.producer_done.wait(10)
        assert settle_background(10)

    def line() -> dict:
        return next(row for row in platform.snapshot(thread_id)["rows"] if row.get("note") == "continuation")

    def panel():
        return next(item for item in list_saved_tasks().items if item.id == task["id"]).active_run

    monkeypatch.setitem(globals(), "settle", lambda *_args: None)  # The run is still going.
    thread_id = run(workflows, platform, fake, task)["thread_id"]
    settled()
    assert line()["run_retry"] == "Trying again in 30 seconds: The provider is busy."
    assert "run_failure" not in line() and panel().retrying is True

    [again] = waiting
    again()
    settled()
    assert line().get("run_retry") is None and panel() is None
    assert latest(workflows, task["id"])["status"] == "completed"


def test_a_run_whose_turn_cannot_start_ends_failed_with_a_reason(workflows, platform, monkeypatch):  # noqa: F811
    from row_bot.application import conversation_followups

    def no_worker(*args, **kwargs):
        raise RuntimeError("cannot start new thread")

    monkeypatch.setattr(conversation_followups, "start", no_worker)
    done = run(workflows, platform, Recording(), create(workflows))
    assert done["status"] == "failed"
    assert done["notice"] == "The run couldn't start. Check this workflow's model, then run it again."
    assert not workflows.get_running_tasks()


def test_the_workflows_always_ask_apps_reach_every_turn_of_its_conversation(workflows, platform):  # noqa: F811
    """N9: the person's own rule holds in the workflow's turns under every approval level."""
    seen: list[dict] = []

    class Rules(Recording):
        def stream(self, text, enabled_tools, config, *, stop_event=None):
            seen.append(dict(config["configurable"].get("person_rules") or {}))
            yield from super().stream(text, enabled_tools, config, stop_event=stop_event)

    task = create(workflows)
    workflows.update_task(task["id"], always_ask=["builtin:account:x"], safety_mode="full")
    run(workflows, platform, Rules(reply("Done.")), workflows.get_task(task["id"]))
    assert seen == [{"step": False, "items": ["builtin:account:x"]}]


# ── What reaches the channels (5.3.1 G8) ─────────────────────────────────────


@pytest.fixture
def delivered(workflows, monkeypatch) -> list[str]:
    """What each run sent to the workflow's channels (none are real here)."""
    sent: list[str] = []

    def deliver(task, text, **_):
        sent.append(text)
        return "delivered", "Delivered to Telegram"
    monkeypatch.setattr(workflows, "_deliver_to_channels", deliver)
    return sent


def test_each_delivery_says_first_what_the_run_did(workflows, platform, delivered):  # noqa: F811
    report = run(workflows, platform, Recording(reply("Three new posts about local AI today.")),
                 create(workflows, "Read what's new about local AI."))
    fake = Recording((("interrupt", X_POST),), posted())
    task = create(workflows)
    waiting = run(workflows, platform, fake, task)
    resolve(platform, pending_approval(workflows, waiting["thread_id"]), "approve", "approve-post")
    settle(platform, waiting["thread_id"])

    assert report["status"] == "completed"
    assert delivered == ["Finished · nothing was posted or sent\n\nThree new posts about local AI today.",
                         f"Sent · Posted on X as @row_bot_ai: {POST_LINK}\n\nPosted."]
    assert latest(workflows, task["id"])["status_message"] == "Delivered to Telegram"


def test_only_when_it_needs_me_sends_a_run_that_didnt_finish_and_nothing_else(
        workflows, platform, delivered, monkeypatch):  # noqa: F811
    from row_bot import workflow_turns
    monkeypatch.setattr(workflow_turns, "RETRY_WAITS", ())
    quiet = create(workflows, "Read what's new.")
    workflows.update_task(quiet["id"], send_results="needs_me")
    fake = Recording(reply("Nothing new."), (("error", "The provider is busy."),))
    done = run(workflows, platform, fake, workflows.get_task(quiet["id"]))
    failed = run(workflows, platform, fake, workflows.get_task(quiet["id"]))

    assert (done["status"], done["status_message"]) == ("completed", "")
    assert failed["status"] == "failed"
    assert delivered == [f"Didn't finish · {failed['notice']}"]


def test_a_daily_digest_sends_one_line_per_run_once_a_day_from_six(workflows, platform, delivered):  # noqa: F811
    from datetime import datetime, timedelta
    task = create(workflows, "Read what's new.", name="Daily read")
    workflows.update_task(task["id"], send_results="digest")
    fake = Recording(reply("One new release."), (("interrupt", X_POST),), posted())
    first = run(workflows, platform, fake, workflows.get_task(task["id"]))
    waiting = run(workflows, platform, fake, workflows.get_task(task["id"]))
    resolve(platform, pending_approval(workflows, waiting["thread_id"]), "approve", "approve-post")
    settle(platform, waiting["thread_id"])
    assert delivered == [], "a digest workflow sends nothing per run"
    assert first["status"] == "completed"
    # A fixed clock: both runs end just after six, and the first digest goes the next evening (I34: its
    # window was the last 24 hours, so these two fell outside it).
    with closing(workflows._get_conn()) as conn, conn:
        run_ids = [row[0] for row in conn.execute(
            "SELECT id FROM task_runs WHERE task_id = ? ORDER BY started_at", (task["id"],)).fetchall()]
        for run_id, ended in zip(run_ids, ("2026-06-10T18:02:00", "2026-06-10T18:04:00")):
            conn.execute("UPDATE task_runs SET finished_at = ? WHERE id = ?", (ended, run_id))
    read, finished = datetime(2026, 6, 10, 18, 2).astimezone(), datetime(2026, 6, 10, 18, 4).astimezone()
    evening = datetime(2026, 6, 11, 18, 5).astimezone()

    assert workflows.send_due_digests(evening.replace(hour=17, minute=59)) == 0, "not before six"
    assert workflows.send_due_digests(evening) == 1
    assert workflows.send_due_digests(evening + timedelta(hours=2)) == 0, "once a day"

    def stamp(moment: datetime) -> str:
        return f"{moment:%H:%M}" if moment.date() == evening.date() else f"{moment:%a %H:%M}"

    [digest] = delivered
    assert digest == (f"Daily digest · 2 runs\n{stamp(read)} · Finished · nothing was posted or sent\n"
                      f"{stamp(finished)} · Sent · Posted on X as @row_bot_ai: {POST_LINK}")


def test_a_workflow_reads_in_full_with_its_messages_notes_time_zone_and_conversation(workflows):
    """W1/W4: rewriting a workflow starts from what it says and keeps, not from a message count."""
    import json

    from row_bot.tools.task_tool import _task_list, _task_update
    task = create(workflows, "Check the release.", "Then say what's new.")
    workflows.update_task(task["id"], schedule="daily:09:00")
    _task_update(task["id"], notes="Release 5.3.0 checked.")

    assert _task_update(task["id"], timezone="Mars/Olympus").startswith(
        "Error updating task: timezone must be an IANA zone such as Europe/London")
    assert "Time zone: Europe/London" in _task_update(task["id"], timezone="Europe/London")
    detail = json.loads(_task_list(task_id=task["id"]))

    assert detail["messages"] == ["Check the release.", "Then say what's new."]
    assert (detail["notes"], detail["schedule"], detail["timezone"]) == (
        "Release 5.3.0 checked.", "daily:09:00", "Europe/London")
    assert detail["conversation"].startswith("not yet"), "it hasn't run, so it has no conversation yet"
    listed = json.loads(_task_list())
    assert [entry["timezone"] for entry in listed if entry["id"] == task["id"]] == ["Europe/London"]


def test_a_one_off_run_is_not_asked_to_keep_notes_for_a_next_run(workflows, platform):  # noqa: F811
    """U21: a workflow that runs once has no next run, so its message comes without notes or the ask to keep them."""
    fake = Recording(reply("The workspace holds 3 files."))
    task = create(workflows, "List the files in the workspace.")
    workflows.update_task(task["id"], at="2027-01-01T10:00", schedule=None)

    done = run(workflows, platform, fake, workflows.get_task(task["id"]))

    assert fake.prompts[0] == "List the files in the workspace."
    assert done["status"] == "completed"


def test_a_run_the_main_model_cant_answer_is_finished_by_the_backup_model(workflows, platform, monkeypatch, tmp_path):  # noqa: F811
    """#140: the 7am run when the main model's provider is down: the backup answers it."""
    import row_bot.agent as agent
    from row_bot import threads
    from row_bot.providers import backup, saved_model_settings
    from row_bot.tools import registry as tool_registry

    backup_ref = "model:openai:gpt-5-mini"
    monkeypatch.setattr(saved_model_settings, "SETTINGS_PATH", tmp_path / "model_settings.json")
    backup.save_setting(enabled=True, ref=backup_ref)
    fake = Recording(reply("Here is today's research."))
    models: list[str] = []

    def run_on(text, enabled, config, *, stop_event=None):
        models.append(config["configurable"].get("model_override") or "")
        if models[-1] != backup_ref:
            backup.note_failure(ConnectionError("Failed to connect to Ollama."))
            yield ("error", "⚠️ API error: Failed to connect to Ollama.")
            return
        yield from fake.stream(text, enabled, config, stop_event=stop_event)

    monkeypatch.setattr(agent, "stream_agent_without_backup", run_on)
    task = create(workflows, "Summarise what's new.")
    platform.stream_factory = agent.stream_agent  # the real wrapper, over the fake run
    thread_id = workflows._prepare_task_thread(workflows.get_task(task["id"]))
    with sqlite3.connect(threads.DB_PATH) as connection:
        connection.execute("UPDATE thread_meta SET model_override='model:ollama:qwen3:8b' WHERE thread_id=?",
                           (thread_id,))
    workflows.run_task_background(task["id"], thread_id, [t.name for t in tool_registry.get_enabled_tools()])
    settle(platform, thread_id)

    record = latest(workflows, task["id"])
    assert models == ["model:ollama:qwen3:8b", backup_ref]
    assert (record["status"], record["notice"]) == ("completed", "Here is today's research.")


@pytest.fixture
def real_delivery(platform):  # noqa: F811
    """The real delivery, taken before ``workflows`` stands in for it."""
    from row_bot import tasks
    return tasks._deliver_to_channels


def test_in_a_sandbox_a_run_delivers_to_its_made_up_outbox_and_says_which_file(
        platform, real_delivery, workflows, tmp_path, monkeypatch):  # noqa: F811
    """X5: in a sandbox's own process a workflow's delivery is written to its outbox, never sent to anyone, a
    made-up target made for each channel it needs; the run's "What it did" names each file and opens it."""
    from row_bot import sandbox_outbox
    from row_bot.application.attachments import read_attachment
    from row_bot.application.task_delivery_controls import _snapshot
    from row_bot.channels import registry
    from tests.fixtures.channels import FakeChannel

    monkeypatch.setattr(workflows, "_deliver_to_channels", real_delivery)
    monkeypatch.setattr(registry, "_channels", {})
    monkeypatch.setattr(registry, "_channel_sources", {})
    real = FakeChannel(name="telegram", display_name="Telegram", default_target="owner")
    real._running = True
    registry.register(real)
    workspace = tmp_path / "box" / "workspace"
    monkeypatch.setenv("ROW_BOT_WORKSPACE", str(workspace))
    monkeypatch.setenv("ROW_BOT_SANDBOX_OF", str(tmp_path / "host"))
    assert sandbox_outbox.register_channels()
    assert [item["label"] for item in _snapshot()["channels"]] == ["Email outbox", "Telegram", "Telegram outbox"]
    task_id = workflows.create_task("Daily read", prompts=["Read what's new."],
                                    channels=["outbox-slack", "telegram"], apply_default_skills=False)
    assert "Slack outbox" in [item["label"] for item in _snapshot()["channels"]], "made when a workflow needs it"

    report = run(workflows, platform, Recording(reply("Two new posts.")), workflows.get_task(task_id))

    assert report["status"] == "completed" and real.messages == [], "nothing reaches anyone"
    actions = json.loads(report["actions_json"])
    # Each line says which outbox and that nothing was sent, not a file's path (F11).
    assert sorted((item["title"], item["result"]) for item in actions) == [
        ("Slack outbox", "Saved here, not sent"), ("Telegram outbox", "Saved here, not sent")]
    slack = next(item for item in actions if item["title"] == "Slack outbox")
    (written,) = [path.read_text(encoding="utf-8") for path in (workspace / "outbox").glob("*slack-outbox*.md")]
    assert written.startswith("# Daily read") and "Slack outbox" in written and "Two new posts." in written
    metadata, data = read_attachment(slack["file"])  # One tap from the run: the file itself, in its chat.
    assert data.decode("utf-8") == written and metadata["mime_type"] == "text/markdown"
    # The file says when in words, as the person reads it: "4 Dec 2026, 09:02" (F21).
    assert re.search(r"Slack outbox · to you · \d{1,2} [A-Z][a-z]{2} \d{4}, \d\d:\d\d\n", written), written
    # Telegram, set up here, is the Telegram outbox there too: its file says so, as a model reads it (F5).
    assert list((workspace / "outbox").glob("*telegram-outbox*.md"))
    # So is a workflow's single delivery target ("Every morning at 8, a reminder on Telegram"); the outbox itself
    # needs no one to address, where qwen was refused for want of a chat id.
    for channel in ("telegram", "outbox-telegram"):
        reminder = workflows.create_task("Drink water", prompts=["Drink some water."], delivery_channel=channel,
                                         delivery_target="owner" if channel == "telegram" else None,
                                         apply_default_skills=False)
        status, said = real_delivery(workflows.get_task(reminder), "Drink some water.")
        assert status == "delivered" and "telegram-outbox-drink-water" in said, said
    assert real.messages == []


def test_a_sandbox_workflow_saved_with_a_made_up_target_keeps_delivering_to_its_outbox(
        platform, real_delivery, workflows, tmp_path, monkeypatch):  # noqa: F811
    """F5: outbox targets were named "made-up-…" before 5.6, which a model read as fake data. A sandbox's
    workflow saved then moves to the outbox name when the sandbox starts, and its delivery still lands there."""
    from row_bot import sandbox_outbox
    from row_bot.application.task_delivery_controls import _snapshot
    from row_bot.channels import registry

    monkeypatch.setattr(workflows, "_deliver_to_channels", real_delivery)
    monkeypatch.setattr(registry, "_channels", {})
    monkeypatch.setattr(registry, "_channel_sources", {})
    workspace = tmp_path / "box" / "workspace"
    monkeypatch.setenv("ROW_BOT_WORKSPACE", str(workspace))
    monkeypatch.setenv("ROW_BOT_SANDBOX_OF", str(tmp_path / "host"))
    task_id = workflows.create_task("Order replies", prompts=["Answer the new orders."],
                                    channels=["made-up-slack", "made-up-telegram"], apply_default_skills=False)

    assert sandbox_outbox.register_channels()

    assert workflows.get_task(task_id)["channels"] == ["outbox-slack", "outbox-telegram"]
    labels = [item["label"] for item in _snapshot()["channels"]]
    assert labels == ["Email outbox", "Slack outbox", "Telegram outbox"], "one of each, no made-up names left"
    report = run(workflows, platform, Recording(reply("Two replies sent.")), workflows.get_task(task_id))
    sent = sorted((item["title"], item["result"]) for item in json.loads(report["actions_json"]))
    assert sent == [("Slack outbox", "Saved here, not sent"), ("Telegram outbox", "Saved here, not sent")], sent
