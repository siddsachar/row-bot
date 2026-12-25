"""A helper started from a chat about chosen documents searches only those (5.6 H3), however deep it was started.

Real child creation and a real ``documents`` search in the child's own thread; only its model turn is faked.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from tests.subsystem.agents.test_agent_runner import _fresh_agent_runner_modules
from tests.subsystem.client_protocol.test_project_documents import Knowledge, _search

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@pytest.fixture
def helpers(tmp_path, monkeypatch, reload_for_data_dir):
    runner, _runs, _profiles, _context, threads = _fresh_agent_runner_modules(
        tmp_path, monkeypatch, reload_for_data_dir)
    from row_bot import chat_projects, conversation_documents, project_documents
    from row_bot.agent_settings import AgentRuntimeSettings, save_agent_runtime_settings

    save_agent_runtime_settings(AgentRuntimeSettings(max_spawn_depth=2))
    knowledge = Knowledge(tmp_path / "data", monkeypatch)
    knowledge.read("doc-garden", "Garden notes.txt", ["Water the tomato beds at dawn."])
    knowledge.read("doc-acme", "Acme contract.pdf", ["Each invoice is due in 30 days."])
    garden = chat_projects.create_project("Garden")["id"]
    project_documents.add(garden, ["doc-garden"])
    # The project searches the garden notes; the chat in it is what each test points somewhere.
    chat = threads.create_thread("Parent", model_override="model:test", chat_project_id=garden)
    found: list[str] = []

    def turn(prompt, enabled_tool_names, config, *, stop_event):
        found.append(_search(config["configurable"]["thread_id"], "tomato invoice"))
        return "done"

    monkeypatch.setattr(runner, "_invoke_agent", turn)

    def ask(parent: str, run_id: str = "") -> tuple[dict, str]:
        run = runner.spawn_agent_run("Look into it.", parent_thread_id=parent, parent_run_id=run_id, wait=True)
        return run, found[-1]

    return SimpleNamespace(chat=chat, ask=ask, documents=conversation_documents, runner=runner, threads=threads)


def _saved_chats(threads) -> int:
    with closing(sqlite3.connect(threads.DB_PATH)) as conn:
        return conn.execute("SELECT COUNT(*) FROM thread_meta").fetchone()[0]


def test_a_helper_and_its_own_helper_search_only_the_chats_documents(helpers) -> None:
    helpers.documents.point_at(helpers.chat, ["doc-acme"])

    child, said = helpers.ask(helpers.chat)
    grandchild, deeper = helpers.ask(child["thread_id"], child["id"])

    for found in (said, deeper):
        assert found.startswith("Searched the 1 document this chat is about only.")
        assert "invoice is due" in found and "tomato beds" not in found
    assert grandchild["depth"] == 2
    assert "Acme contract.pdf" in helpers.documents.turn_line(grandchild["thread_id"], searchable=True)
    # What the helper keeps is its own: the chat pointed elsewhere later doesn't change it.
    helpers.documents.point_at(helpers.chat, [])
    assert helpers.documents.picks(child["thread_id"]) == ["doc-acme"]


def test_a_helper_of_a_chat_about_all_documents_searches_them_all_and_one_without_a_pick_its_projects(
        helpers) -> None:
    _run, said = helpers.ask(helpers.chat)
    assert "tomato beds" in said and "invoice is due" not in said

    helpers.documents.point_at(helpers.chat, [], all_documents=True)
    child, said = helpers.ask(helpers.chat)
    assert "tomato beds" in said and "invoice is due" in said
    _run, deeper = helpers.ask(child["thread_id"], child["id"])
    assert "tomato beds" in deeper and "invoice is due" in deeper


def test_a_helper_whose_documents_cant_be_copied_searches_nothing(helpers, monkeypatch) -> None:
    helpers.documents.point_at(helpers.chat, ["doc-acme"])
    with monkeypatch.context() as broken:
        broken.setattr(helpers.documents, "copy_picks", lambda *_args: 1 / 0)
        child, said = helpers.ask(helpers.chat)

    assert said.startswith("Nothing was searched: the documents this chat is about")
    assert "tomato" not in said and "invoice" not in said
    # Nor does a helper of its own.
    _run, deeper = helpers.ask(child["thread_id"], child["id"])
    assert deeper == said


def test_a_helper_doesnt_start_when_not_even_the_refusal_can_be_saved(helpers, monkeypatch) -> None:
    helpers.documents.point_at(helpers.chat, ["doc-acme"])
    before = _saved_chats(helpers.threads)
    monkeypatch.setattr(helpers.documents, "_save", lambda *_args: 1 / 0)

    with pytest.raises(helpers.runner.AgentRunnerError):
        helpers.ask(helpers.chat)

    assert _saved_chats(helpers.threads) == before
