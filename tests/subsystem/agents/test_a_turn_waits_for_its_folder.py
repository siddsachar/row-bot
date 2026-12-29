"""A chat's turn takes its code folder when a tool first uses it, and always gives it back.

Real turns, approvals, folder records and locks; only the model is scripted.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event
import time

from langchain_core.tools import tool
import pytest

from tests.contracts.client_platform.test_headless_lifecycle import command, platform  # noqa: F401
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = pytest.mark.subsystem
CHAT, FOLDER = "conversation-a", "shared-folder"
KEY = f"developer:{FOLDER}"
WAIT = 30.0


def _until(done, failure: str) -> None:
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        if done():
            return
        time.sleep(0.02)
    raise AssertionError(failure)


def test_a_turn_that_ends_while_its_tool_takes_the_folder_leaves_it_free(platform, monkeypatch):  # noqa: F811
    from row_bot import agent_runs
    from row_bot.application.conversation_writer import hold_folder, writer_run

    acquire, taken, ending = agent_runs.acquire_agent_write_lock, Event(), Event()

    def slow(*args, **kwargs):
        got = acquire(*args, **kwargs)  # The folder is this turn's; the turn ends before its tool hears it.
        taken.set()
        assert ending.wait(WAIT)
        time.sleep(0.2)  # Its end has begun, and waits for this tool.
        return got

    monkeypatch.setattr(agent_runs, "acquire_agent_write_lock", slow)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with writer_run(CHAT, FOLDER, "ends", Event()) as run_id:
            tool_call = pool.submit(hold_folder, run_id)
            assert taken.wait(WAIT)
            ending.set()
        tool_call.result(WAIT)
    assert agent_runs.get_agent_write_lock(KEY) is None
    monkeypatch.setattr(agent_runs, "acquire_agent_write_lock", acquire)
    with writer_run("conversation-b", FOLDER, "next", Event()) as run_id:
        assert hold_folder(run_id)


@pytest.mark.parametrize("again", [True, False])
def test_a_try_that_fails_just_after_taking_the_folder_never_keeps_it(platform, monkeypatch, again):  # noqa: F811
    from row_bot import agent_runs
    from row_bot.application.conversation_writer import hold_folder, writer_run

    acquire, tries = agent_runs.acquire_agent_write_lock, []

    def failing(*args, **kwargs):
        got = acquire(*args, **kwargs)
        tries.append(got)
        if len(tries) == 1:
            raise OSError("the disk is full")
        return got

    monkeypatch.setattr(agent_runs, "acquire_agent_write_lock", failing)
    with writer_run(CHAT, FOLDER, "fails", Event()) as run_id:
        with pytest.raises(OSError):
            hold_folder(run_id)
        if again:  # The turn's next tool has the folder: it doesn't wait for its own turn.
            assert hold_folder(run_id)
    assert agent_runs.get_agent_write_lock(KEY) is None


def test_a_wait_that_cannot_be_shown_still_ends_with_the_folder(platform, monkeypatch):  # noqa: F811
    from row_bot import agent_runs
    from row_bot.application.conversation_writer import hold_folder, waiting_for_folder, writer_run

    def unsaid(*_args, **_kwargs):
        raise OSError("the disk is full")

    agent_runs.create_agent_run(run_id="holder", status="running", thread_id="other-chat", prompt="Other work")
    assert agent_runs.acquire_agent_write_lock(KEY, "holder")
    with ThreadPoolExecutor(max_workers=1) as pool:
        with writer_run(CHAT, FOLDER, "waits", Event()) as run_id:
            monkeypatch.setattr(agent_runs, "update_agent_status", unsaid)
            tool_call = pool.submit(hold_folder, run_id)
            _until(lambda: waiting_for_folder() == {CHAT}, "it never waited")
            agent_runs.release_agent_write_lock(run_id="holder")
            assert tool_call.result(WAIT) is True
            assert agent_runs.get_agent_write_lock(KEY)["run_id"] == run_id
    assert agent_runs.get_agent_write_lock(KEY) is None and not waiting_for_folder()


def test_stop_ends_a_turn_that_waits_for_the_folder_after_an_approval(platform, monkeypatch, tmp_path):  # noqa: F811
    from row_bot import agent, agent_runs, threads
    from row_bot.application import client_platform
    from row_bot.application.conversation_writer import require_execution_writer, waiting_for_folder
    from row_bot.conversation_resources import bind, list_bindings
    from row_bot.developer import storage
    from row_bot.tools import approval_gate

    monkeypatch.setattr(client_platform, "client_platform_service", platform)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "block")
    monkeypatch.setattr(storage, "DEVELOPER_DIR", tmp_path / "developer")
    monkeypatch.setattr(storage, "WORKSPACES_PATH", tmp_path / "developer" / "workspaces.json")
    folder = tmp_path / "site"
    folder.mkdir()
    workspace = storage.add_or_update_local_workspace(str(folder))
    bind(CHAT, "workspace", workspace.id, role="primary", expected_revision=list_bindings(CHAT).revision)
    key = f"developer:{workspace.id}"

    @tool
    def write_note() -> str:
        """Write a note in the code folder, once the person allows it."""
        if approval_gate.request_approval({"tool": "write_note", "label": "Write a note", "args": {},
                                           "description": "Write a note"}) is not True:
            return "Not written."
        require_execution_writer(workspace.id)
        (folder / "note.txt").write_text("Hello", encoding="utf-8")
        return "Written."

    AgentTurns(monkeypatch, ScriptedModel(responses=[asks(call("write_note", "c1")), says("Done.")], seen=[]),
               [write_note], thread_id=CHAT)
    threads._set_thread_model_override(CHAT, "fixture/model")
    platform.stream_factory, platform.resume_factory = agent.stream_agent, agent.resume_stream_agent
    revision = str(threads.get_thread_composer_context(CHAT)["client_revision"])
    sent = platform.execute(owner_id="owner", idempotency_key="ask", target=CHAT, command=command(
        "conversation.submit", "ask", {"text": "Write it", "model_selection": {
            "provider_id": "fixture", "model_ref": "fixture/model"}}, revision))
    asked = platform.registry.get(sent["execution_id"])
    assert asked.producer_done.wait(WAIT) and asked.status == "waiting_approval"
    # While the card waits for the person, the folder is free for another chat.
    agent_runs.create_agent_run(run_id="holder", status="running", thread_id="other-chat", prompt="Other work")
    assert agent_runs.acquire_agent_write_lock(key, "holder")

    receipt = platform.execute(owner_id="owner", idempotency_key="allow", target=asked.approval_id,
                               command=command("approval.resolve", "allow", {"decision": "approve"}))
    resumed = platform.registry.get(receipt["execution_id"])
    _until(lambda: waiting_for_folder() == {CHAT}, "it never waited for the folder")
    platform.registry.stop(CHAT)

    # The other chat still works there, so only Stop can have ended the wait.
    assert resumed.producer_done.wait(WAIT) and resumed.status == "stopped"
    assert not waiting_for_folder() and not (folder / "note.txt").exists()
    assert agent_runs.get_agent_write_lock(key)["run_id"] == "holder"
