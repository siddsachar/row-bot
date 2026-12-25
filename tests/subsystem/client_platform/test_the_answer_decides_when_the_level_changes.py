"""A card already put to the person is decided by their answer, whatever the chat's level became meanwhile.

The level can be changed while a card waits, and the turn goes on at the new level. Turning on Hands-off there and
pressing Deny ran the action the person had just refused. Here the turns go through the service, the Agent's graph
(rebuilt at each level, as the app does) and the tools' own approvals; only the model and what the actions reach are
fakes. Approval behaviour: these stay in the pull request lane.
"""
# ruff: noqa: F811 -- the imported platform fixture is requested by name.
from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest
from langchain_core.tools import StructuredTool

from tests.contracts.client_platform.test_headless_lifecycle import command, platform  # noqa: F401
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

CHAT = "conversation-a"
DELETE = call("workspace_delete_file", "c1", file_path="old.txt")
WRITE = call("workspace_write_file", "c1", file_path="new.txt", text="Hello")
COMMAND = call("run_command", "c1", command="git commit -m done")
APP = call("mcp_notes_delete_note", "c1", note="Plans")
PAGE = call("press_send", "c1")
PUSH = call("developer_push_current_branch", "c1")
POST = call("post_note", "c1", text="Hello")


@pytest.fixture
def chat(platform, monkeypatch, tmp_path):
    """conversation-a, its tools and what they did."""
    from row_bot import agent, approval_review, full_autonomy, threads
    from row_bot.application import client_platform
    from row_bot.browser.policy import Consequence
    from row_bot.developer import github
    from row_bot.tools import approval_gate, browser_tool, developer_tool, registry, shell_tool

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(client_platform, "client_platform_service", platform)  # One service, as in the app.
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "old.txt").write_text("Old notes", encoding="utf-8")
    (workspace / "older.txt").write_text("Older notes", encoding="utf-8")
    full_autonomy.confirm()
    # The reviewer hands everything to the person.
    monkeypatch.setattr(approval_review, "review", lambda payload, **_: approval_review.ReviewVerdict("ask", "Yours."))
    done: list[str] = []

    def ran(_session, line, **_options):
        done.append(line)
        return {"output": "ok", "exit_code": 0, "duration": 0.1, "cwd": str(workspace), "command": line}

    monkeypatch.setattr(shell_tool.ShellSession, "run_command", ran)
    monkeypatch.setattr(developer_tool, "_active_workspace",
                        lambda write=False: (SimpleNamespace(name="Fixture", path=str(workspace)), workspace))
    monkeypatch.setattr(github, "_run", lambda args, **_: done.append("push") or subprocess.CompletedProcess(
        args, 0, stdout="pushed", stderr=""))

    def delete_note(note: str) -> str:
        """Delete a note."""
        done.append(f"note {note}")
        return "Deleted."

    def press_send() -> str:
        """Press Send on the page."""
        session = SimpleNamespace(set_waiting=lambda *_: None)
        refusal = browser_tool._ask_first(session, CHAT, "browser_click", Consequence("send", "mail.example", "Send"),
                                          "https://mail.example/", "press")
        if refusal is None:
            done.append("sent")
        return refusal or "Pressed."

    def post_note(text: str) -> str:
        """Post a note, which only the person approves."""
        refusal, _line = approval_gate.person_approval(
            {"tool": "post_note", "label": "Post a note", "description": text, "args": {"text": text}},
            binding=approval_gate.call_binding("post_note", {"text": text}))
        if refusal is not True:
            return "Not posted."
        done.append("posted")
        return "Posted."

    def offered(level: str) -> list:
        """The tools as the Agent offers them at this level."""
        files, shell = registry.get_tool("filesystem"), registry.get_tool("shell")
        app = StructuredTool.from_function(delete_note, name="mcp_notes_delete_note")
        tools = [tool for owner in (files, shell) for tool in owner.as_langchain_tools()
                 if tool.name in {"workspace_delete_file", "workspace_write_file", "run_command"}]
        tools += [app, StructuredTool.from_function(press_send), StructuredTool.from_function(post_note),
                  StructuredTool.from_function(developer_tool._push_current_branch, name=PUSH["name"],
                                               description="Push.")]
        return agent._gate_changes(tools, {*files.destructive_tool_names, app.name}, level, {app.name})

    class Chat:
        def __init__(self) -> None:
            self.done, self.workspace = done, workspace

        def asks_for(self, *calls) -> None:
            """The person's message, on Ask: the model makes these calls in one step, and the turn waits."""
            self.works_as(asks(*calls), says("Done."))
            self._run("conversation.submit", CHAT, {
                "text": "Tidy up", "model_selection": {"provider_id": "fixture", "model_ref": "fixture/model"}})
            assert done == [] and self.waiting()

        def works_as(self, *replies) -> None:
            """The model's replies; the chat is on Ask."""
            model = ScriptedModel(responses=list(replies), seen=[])
            by_level = {level: AgentTurns(monkeypatch, model, offered(level), thread_id=CHAT)
                        for level in ("approve", "block")}

            def graph(*_args, **_kwargs):
                turns = by_level["block" if agent.get_approval_mode() == "block" else "approve"]
                agent._current_canonical_tools_var.set(turns.canonical_tools)
                return turns.graph

            monkeypatch.setattr(agent, "get_agent_graph", graph)
            platform.stream_factory, platform.resume_factory = agent.stream_agent, agent.resume_stream_agent
            threads._set_thread_model_override(CHAT, "fixture/model")
            self.level("approve")

        def level(self, level: str) -> None:
            """The person picks a level in the chat's own control."""
            self._run("conversation.controls", CHAT, {"runtime_mode": "agent", "profile_id": "",
                                                      "approval_mode": level})

        def waiting(self) -> list[str]:
            from row_bot.tasks import _get_conn

            for handle in platform.registry.active(CHAT):
                assert handle.producer_done.wait(20)
            with _get_conn() as conn:
                return [str(row[0]) for row in conn.execute(
                    "SELECT id FROM approval_requests WHERE source_thread_id = ? AND status = 'pending'", (CHAT,))]

        def answer(self, decision: str) -> None:
            [card] = self.waiting()
            self._run("approval.resolve", card, {"decision": decision})
            self.waiting()

        def answer_from(self, source: str, approved: bool) -> None:
            """The same card, answered where a chat app (or Buddy) shows it."""
            from row_bot.tasks import _get_conn, respond_to_approval

            [card] = self.waiting()
            with _get_conn() as conn:
                token = conn.execute("SELECT resume_token FROM approval_requests WHERE id=?", (card,)).fetchone()[0]
            assert respond_to_approval(token, approved, source=source) is True
            self.waiting()

        def results(self) -> list[str]:
            return [str(message.content) for message in threads.get_latest_checkpoint_messages(CHAT)
                    if message.type == "tool"]

        def did(self, action: dict) -> bool:
            """Whether the action took place."""
            if action is DELETE:
                return not (workspace / "old.txt").exists()
            if action is WRITE:
                return (workspace / "new.txt").exists()
            return action is not POST and bool(done) or action is POST and "posted" in done

        def _run(self, kind: str, target: str, payload: dict) -> None:
            self.count = getattr(self, "count", 0) + 1
            label = f"{kind}-{self.count}"
            revision = (str(threads.get_thread_composer_context(CHAT)["client_revision"]),) if target == CHAT else ()
            platform.execute(owner_id="owner", idempotency_key=label, target=target,
                             command=command(kind, label, payload, *revision))

    return Chat()


ACTIONS = pytest.mark.parametrize("action", [COMMAND, DELETE, WRITE, APP, PAGE, PUSH],
                                  ids=["command", "delete", "new-file", "app", "browser", "push"])


@ACTIONS
@pytest.mark.parametrize("level", ["auto", "full"])
def test_a_no_stands_after_the_level_was_loosened(chat, action, level):
    chat.asks_for(action)
    chat.level(level)
    chat.answer("deny")

    assert not chat.did(action)
    assert chat.waiting() == []


@ACTIONS
@pytest.mark.parametrize("level", ["approve", "auto", "full"])
def test_a_yes_runs_it_once_at_every_level_that_allows_it(chat, action, level):
    chat.asks_for(action)
    chat.level(level)
    chat.answer("approve")

    assert chat.did(action) and len(chat.done) <= 1
    assert chat.waiting() == []


@ACTIONS
def test_a_yes_never_runs_what_block_refuses(chat, action):
    """Put on Block while the card waited: the yes doesn't get past Block, and the result says why."""
    chat.asks_for(action)
    chat.level("block")
    chat.answer("approve")

    assert not chat.did(action)
    [result] = chat.results()
    assert "Block" in result and "no tool named" not in result
    assert chat.waiting() == []


@pytest.mark.parametrize("source", ["telegram", "buddy"])
def test_a_no_given_somewhere_else_stands_too(chat, source):
    chat.asks_for(DELETE)
    chat.level("full")
    chat.answer_from(source, False)

    assert not chat.did(DELETE)


@pytest.mark.parametrize(("answer", "ran"), [("deny", False), ("approve", True)])
def test_one_card_for_two_actions_answers_both(chat, answer, ran):
    chat.asks_for(COMMAND, call("workspace_delete_file", "c2", file_path="old.txt"))
    chat.level("full")
    chat.answer(answer)

    assert (chat.did(COMMAND), chat.did(DELETE)) == (ran, ran)
    assert chat.waiting() == []


@pytest.mark.parametrize(("first", "second"), [("deny", "approve"), ("approve", "deny")])
def test_two_cards_of_one_step_each_keep_their_own_answer(chat, first, second):
    """What only the person approves is asked by itself, and what waits beside it asks again afterwards: also with
    Hands-off turned on while the first card waited, which would have run the second without asking."""
    chat.asks_for(POST, call("workspace_delete_file", "c2", file_path="old.txt"))
    chat.level("full")
    chat.answer(first)
    assert chat.did(POST) is (first == "approve") and not chat.did(DELETE)

    chat.answer(second)
    assert chat.did(POST) is (first == "approve") and chat.did(DELETE) is (second == "approve")
    assert chat.waiting() == []


@pytest.mark.parametrize("answer", ["deny", "approve"])
def test_a_helpers_card_is_decided_by_its_answer(chat, platform, answer):
    from row_bot import agent_runner, threads
    from row_bot.tasks import get_pending_approvals

    chat.works_as(asks(DELETE), says("Tidied."))
    run = agent_runner.spawn_agent_run("Tidy the notes.", parent_thread_id=CHAT, profile="worker",
                                       enabled_tool_names=["filesystem"], wait=True)
    assert run["status"] == "waiting_approval", run
    chat.level("full")
    threads._set_thread_approval_mode(run["thread_id"], "full")
    [card] = [row["id"] for row in get_pending_approvals() if row["agent_run_id"] == run["id"]]
    platform._resolve_approval(card, {"decision": answer})
    agent_runner.wait_for_agent_run(run["id"], timeout=20)

    assert chat.did(DELETE) is (answer == "approve")


def test_approve_runs_nothing_in_a_helper_whose_chat_was_put_on_block(chat, platform):
    from row_bot import agent_runner
    from row_bot.tasks import get_pending_approvals

    chat.works_as(asks(DELETE), says("Tidied."))
    run = agent_runner.spawn_agent_run("Tidy the notes.", parent_thread_id=CHAT, profile="worker",
                                       enabled_tool_names=["filesystem"], wait=True)
    assert run["status"] == "waiting_approval", run
    chat.level("block")
    [card] = [row["id"] for row in get_pending_approvals() if row["agent_run_id"] == run["id"]]
    platform._resolve_approval(card, {"decision": "approve"})
    agent_runner.wait_for_agent_run(run["id"], timeout=20)

    assert not chat.did(DELETE)
