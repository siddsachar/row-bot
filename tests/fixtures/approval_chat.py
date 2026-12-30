"""One chat through the service, the Agent's graph and the tools' own approvals; the model and what the actions
reach are fakes. For the tests of what an approval level decides, and when.
"""
from __future__ import annotations

import subprocess
import uuid
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.tools import StructuredTool

from tests.contracts.client_platform.test_headless_lifecycle import command, platform  # noqa: F401
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

CHAT = "conversation-a"
DELETE = call("workspace_delete_file", "c1", file_path="old.txt")
WRITE = call("workspace_write_file", "c1", file_path="new.txt", text="Hello")
COMMAND = call("run_command", "c1", command="git commit -m done")
APP = call("mcp_notes_delete_note", "c1", note="Plans")
PAGE = call("press_send", "c1")
PUSH = call("developer_push_current_branch", "c1")
POST = call("post_note", "c1", text="Hello")
LOOK = call("look_around", "c0")
ACTIONS = pytest.mark.parametrize("action", [COMMAND, DELETE, WRITE, APP, PAGE, PUSH],
                                  ids=["command", "delete", "new-file", "app", "browser", "push"])


class _Model(ScriptedModel):
    """Lets the test act while the model writes an answer (a reply that calls no tool)."""

    answering: Any = None

    def _generate(self, *args, **kwargs):
        result = super()._generate(*args, **kwargs)
        if not result.generations[0].message.tool_calls:
            self.answering()
        return result


@pytest.fixture
def chat(platform, monkeypatch, tmp_path):  # noqa: F811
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

    def look_around() -> str:
        """Look around; meanwhile the test does what it wants (``Chat.meanwhile``)."""
        before = agent.get_approval_mode()
        chat.meanwhile()
        chat.levels += [before, agent.get_approval_mode()]
        return "Nothing new."

    def offered(level: str) -> list:
        """The tools as the Agent offers them at this level."""
        files, shell = registry.get_tool("filesystem"), registry.get_tool("shell")
        app = StructuredTool.from_function(delete_note, name="mcp_notes_delete_note")
        tools = [tool for owner in (files, shell) for tool in owner.as_langchain_tools()
                 if tool.name in {"workspace_delete_file", "workspace_write_file", "run_command"}]
        tools += [app, StructuredTool.from_function(press_send), StructuredTool.from_function(post_note),
                  StructuredTool.from_function(look_around),
                  StructuredTool.from_function(developer_tool._push_current_branch, name=PUSH["name"],
                                               description="Push.")]
        return agent._gate_changes(tools, {*files.destructive_tool_names, app.name}, level, {app.name})

    class Chat:
        def __init__(self) -> None:
            self.done, self.workspace = done, workspace
            self.profile = ""
            self.levels: list[str] = []  # What each look around read, before and after its meanwhile.
            self.meanwhile: Callable[[], None] = lambda: None
            self.while_answering: Callable[[], None] = lambda: None

        def asks_for(self, *calls) -> None:
            """The person's message, on Ask: the model makes these calls in one step, and the turn waits."""
            self.works_as(asks(*calls), says("Done."))
            self.says("Tidy up")
            assert done == [] and self.waiting()

        def says(self, text: str) -> None:
            """The person's message."""
            self._run("conversation.submit", CHAT, {
                "text": text, "model_selection": {"provider_id": "fixture", "model_ref": "fixture/model"}})

        def works_as(self, *replies) -> None:
            """The model's replies; the chat is on Ask."""
            model = _Model(responses=list(replies), seen=[], answering=lambda: self.while_answering())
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

        def queues(self, text: str) -> None:
            """The person's message while a turn works: it waits for that turn's end."""
            self._run("conversation.steer", CHAT, {"steering_id": str(uuid.uuid4()), "text": text})

        def settles(self) -> None:
            """Wait until every queued message has had its turn."""
            from row_bot.application import client_queue
            from row_bot.application.client_platform import _COMMAND_LOCK

            for _ in range(5):
                self.waiting()
                with _COMMAND_LOCK:
                    if all(item.state == "consumed" for item in client_queue.read_queue(platform, CHAT).items):
                        break
            self.waiting()

        def level(self, level: str, **changes) -> None:
            """The person picks a level in the chat's own control."""
            self._run("conversation.controls", CHAT, {"runtime_mode": "agent", "profile_id": self.profile,
                                                      "approval_mode": level, **changes})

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

    chat = Chat()
    return chat
