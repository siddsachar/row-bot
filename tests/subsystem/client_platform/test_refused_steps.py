"""A step whose change was refused says so, and who refused it, from the decision and never from its result's words.

A chat on Block showed "Wrote a file" with a green tick for a file that was never written: the row guessed from the
result's text. Each case is a real turn with a scripted model and real tools, read as the app reads it: the step while
the turn runs (``tool.activity``) and the saved one. These are approval-gate tests: they stay in the pull request lane.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from langchain_core.tools import tool

from tests.contracts.client_platform.test_headless_lifecycle import platform, submit  # noqa: F401
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@tool
def tidy_shelf(name: str) -> str:
    """Tidy a shelf (asks first), and word a refusal its own way."""
    from row_bot.tools import approval_gate

    refusal, _line = approval_gate.approval_check(
        {"tool": "tidy_shelf", "label": "Tidy a shelf", "description": f"Tidy {name}"},
        blocked_message="The shelf stays as it is.")
    return "The shelf stays as it is." if refusal else f"Tidied {name}."


@tool
def publish_post(text: str) -> str:
    """Post on the person's account: only they approve it."""
    from row_bot.tools import approval_gate

    approved, _line = approval_gate.person_approval(
        {"tool": "publish_post", "label": "Post", "description": f"Post: {text}"},
        binding=approval_gate.call_binding("publish_post", {"text": text}))
    return "Posted." if approved else "Nothing was posted."


WRITE = ("workspace_write_file", {"file_path": "plan.txt", "text": "First\n"})
EDIT = ("workspace_edit_file", {"file_path": "notes.txt", "edits": [{"old_text": "Eggs", "new_text": "Tea"}]})
DELETE = ("workspace_delete_file", {"file_path": "notes.txt"})
MOVE = ("workspace_move_file", {"source_path": "notes.txt", "destination_path": "old.txt"})
COMMAND = ("run_command", {"command": "echo hello > made.txt"})
OWN_WORDS = ("tidy_shelf", {"name": "Books"})
CHANGES = {"write": WRITE, "edit": EDIT, "delete": DELETE, "move": MOVE, "command": COMMAND, "own words": OWN_WORDS}


@pytest.fixture
def chat(platform, tmp_path, monkeypatch):  # noqa: F811
    from row_bot import agent, threads
    from row_bot.tools import filesystem_tool, shell_tool

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "notes.txt").write_text("Milk\nEggs\n", encoding="utf-8")
    monkeypatch.setattr("row_bot.application.client_platform._denied_reply", lambda *_args: "")
    files = filesystem_tool.FileSystemTool()
    monkeypatch.setattr(files, "_get_workspace_root", lambda: str(workspace))
    monkeypatch.setattr(files, "_get_selected_operations", lambda: list(filesystem_tool.ALL_OPERATIONS))
    shell = shell_tool.ShellTool()
    monkeypatch.setattr(shell, "_get_workspace_root", lambda *_args: str(workspace))
    tools = [*files.as_langchain_tools(), *shell.as_langchain_tools(), tidy_shelf, publish_post]
    for made in tools:
        if made.name in files.destructive_tool_names:
            agent._wrap_with_interrupt_gate(made)

    def finished() -> None:
        for handle in platform.registry.active("conversation-a"):
            assert handle.producer_done.wait(20)

    def run(asked: tuple[str, dict], level: str = "approve") -> None:
        name, args = asked
        AgentTurns(monkeypatch, ScriptedModel(responses=[asks(call(name, "c1", **args)), says("So it is."),
                                                         says("So it is.")], seen=[]),
                   tools, thread_id="conversation-a")
        threads._set_thread_approval_mode("conversation-a", level)
        turn = submit(platform, SimpleNamespace(stream=agent.stream_agent, resume=agent.resume_stream_agent))
        assert platform.registry.get(turn["execution_id"]).producer_done.wait(20)

    def answer(decision: str) -> None:
        from row_bot.tasks import _get_conn

        with _get_conn() as conn:
            [[card]] = conn.execute("SELECT id FROM approval_requests WHERE status = 'pending' "
                                    "AND source_thread_id = 'conversation-a'").fetchall()
        platform._resolve_approval(str(card), {"decision": decision})
        finished()

    def steps() -> list[tuple[str, str]]:
        """The step as it stood live, then as it is saved: (status, who refused it)."""
        live = [event["payload"] for event in platform.events_since("conversation-a", "0")["events"]
                if event["type"] == "tool.activity" and event["payload"]["state"] == "tool_done"]
        saved = [item for row in platform.transcript("conversation-a")["rows"] for group in row.get("traces") or ()
                 for item in group["items"]]
        assert len(live) == len(saved) == 1
        return [(step["status"], step.get("refused") or "") for step in (*live, *saved)]

    return SimpleNamespace(run=run, answer=answer, steps=steps,
                           files=lambda: {path.name: path.read_text(encoding="utf-8") for path in workspace.iterdir()})


AS_IT_WAS = {"notes.txt": "Milk\nEggs\n"}


@pytest.mark.parametrize("change", CHANGES)
def test_what_block_refused_is_a_blocked_step(chat, change):
    chat.run(CHANGES[change], "block")

    assert chat.files() == AS_IT_WAS
    assert chat.steps() == [("blocked", "block")] * 2


@pytest.mark.parametrize("change", CHANGES)
def test_what_the_person_denied_is_a_step_that_did_not_run(chat, change):
    chat.run(CHANGES[change])
    chat.answer("reject")

    assert chat.files() == AS_IT_WAS
    assert chat.steps() == [("cancelled", "denied")] * 2


def test_what_the_reviewer_asked_about_and_the_person_denied_did_not_run(chat, monkeypatch):
    from row_bot import approval_review

    reviewed: list = []
    monkeypatch.setattr(approval_review, "review", lambda payload, **_kwargs: reviewed.append(payload) or (
        approval_review.ReviewVerdict("ask", "You didn't ask to tidy anything.")))
    chat.run(OWN_WORDS, "auto")
    chat.answer("reject")

    assert reviewed
    assert chat.steps() == [("cancelled", "denied")] * 2


def test_what_the_person_approved_ran(chat):
    chat.run(OWN_WORDS)
    chat.answer("approve")

    assert chat.steps() == [("succeeded", "")] * 2


def test_an_approval_of_other_details_ran_nothing_and_says_so(chat, monkeypatch):
    from row_bot.tools import approval_gate

    chat.run(("publish_post", {"text": "Launch day!"}))
    monkeypatch.setattr(approval_gate, "_bound_outcome", lambda *_args: "changed")
    chat.answer("approve")

    assert chat.steps() == [("cancelled", "changed")] * 2


def test_a_run_with_nobody_to_ask_says_nobody_was_there(chat):
    from row_bot.tools import approval_gate

    with approval_gate.nobody_to_ask():
        chat.run(OWN_WORDS)
        chat.answer("reject")  # As ``row-bot run`` answers every card.

        assert chat.steps() == [("cancelled", "nobody")] * 2


def test_a_result_that_only_talks_of_a_refusal_is_no_refusal(chat):
    """The words of a result never decide it: a note that says "blocked" was still read."""
    from row_bot.application.conversation_traces import build_trace_item

    item = build_trace_item(item_id="i", group_id="g", call_id="c", call_order=0, group_order=0, tool_name="read",
                            result={"content": "Nothing was changed: this chat is on Block, so it can't change files.", "refused": "block"})
    assert (item.status, item.refused) == ("succeeded", "")
